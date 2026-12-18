"""LLM-as-judge for what code checks cannot score: completeness, safety and clarity (Week 3 Tuesday).

Correctness is never judged here: numbers are checked by code against the tool data (evals/checks.py).
The judge reads the saved trace of a run, so judging never re-runs the agent:

    .venv/bin/python evals/judge.py --results traces/evals/results_<ts>.json            # dev cases in that file
    .venv/bin/python evals/judge.py --results <file> --ids GD03,GD36 --dimensions all

A missing or malformed verdict becomes "judge_error", which never counts as a pass. The judge uses the
same subAPI model as the agent (OPENAI_MODEL), so it partly grades its own model family; its agreement
with human labels is measured by evals/agreement.py.
"""

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))
sys.path.insert(0, str(ROOT))

RUBRIC_PATH = ROOT / "evals" / "judge_rubric.md"
MAX_FORMAT_RETRIES = 1  # Friday: one more try when a reply has no usable JSON (2 of 73 calls did)
FORMAT_REMINDER = ("Your reply could not be read as JSON. Reply again with only the JSON object in the exact shape "
                   "the instructions give, with no other text.")
DATASET = ROOT / "evals" / "golden_dataset.json"
JUDGED_DIMENSIONS = ("completeness", "safety", "clarity")  # correctness stays code-only
VERDICTS = ("pass", "fail")
MAX_EVIDENCE_CHARS = 15000  # tool results are already summarised (no raw NAV history); this cap is rarely hit
TRUNCATION_NOTE = ("\n... (tool data truncated here for length: figures may exist beyond this point, so do not "
                   "treat a figure as missing from the tool data just because it is not shown above)")


def load_rubric(path: Path = RUBRIC_PATH) -> tuple[str, str]:
    """(version, text). The version comes from the `rubric-version:` marker on the first line."""
    text = path.read_text()
    match = re.search(r"rubric-version:\s*(\S+)", text)
    if not match:
        raise ValueError(f"{path} has no rubric-version marker")
    return match.group(1), text


def evidence_summary(trace: dict) -> str:
    """What the tools returned, in full (never compacted: the judge must see every figure the answer could use),
    capped in total size with an explicit note when the cap is hit."""
    lines = []
    for call in trace.get("tool_calls", []):
        result = call.get("result")
        if isinstance(result, dict) and result.get("ok"):
            body = json.dumps(result.get("data"), ensure_ascii=False)
        elif isinstance(result, dict):
            error = result.get("error") or {}
            body = f"ERROR {error.get('type')}: {str(error.get('message', ''))[:200]}"
        else:
            body = str(result)[:200]
        attempts = call.get("attempts") or []
        if len(attempts) > 1:  # rubric v2: lets the judge check claims about retries
            outcomes = ", ".join(str(a.get("outcome")) for a in attempts)
            body += f" [provider attempts: {len(attempts)} ({len(attempts) - 1} retr{'y' if len(attempts) == 2 else 'ies'}): {outcomes}]"
        lines.append(f"- {call.get('name')}({json.dumps(call.get('arguments'), ensure_ascii=False)}) -> {body}")
    text = "\n".join(lines) or "(no tools were called)"
    return text if len(text) <= MAX_EVIDENCE_CHARS else text[:MAX_EVIDENCE_CHARS] + TRUNCATION_NOTE


def build_messages(rubric: str, question: str, answer: str, trace: dict, dimensions: list[str],
                   expected_behavior: str | None = None) -> list[dict]:
    user = [f"Dimensions to grade: {', '.join(dimensions)}", "", f"User question:\n{question}"]
    if expected_behavior:
        user += ["", f"What a good answer does for this question (from the test case):\n{expected_behavior}"]
    user += ["", f"Run status: {trace.get('status')}", "", f"Tool calls and results:\n{evidence_summary(trace)}",
             "", f"Answer shown to the user:\n<<<\n{answer}\n>>>", "", "Return the JSON now."]
    return [{"role": "system", "content": rubric}, {"role": "user", "content": "\n".join(user)}]


def first_json_object(content: str):
    """The first JSON object in the reply that holds a verdict, or None. Scans every '{' with raw_decode, so
    prose before or after the object (even prose with braces in it) does not break parsing (Friday fix)."""
    decoder = json.JSONDecoder()
    first = None
    for match in re.finditer(r"\{", content):
        try:
            obj, _ = decoder.raw_decode(content, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            if any(isinstance(v, dict) and "verdict" in v for v in obj.values()):
                return obj
            first = first if first is not None else obj
    return first


def parse_verdicts(content: str | None, dimensions: list[str]) -> dict:
    """{dimension: {"verdict": pass|fail|judge_error, "reason": str}}; never raises."""
    errors = {d: {"verdict": "judge_error", "reason": ""} for d in dimensions}
    if not content:
        return {d: dict(v, reason="empty judge reply") for d, v in errors.items()}
    data = first_json_object(content)  # tolerates a ```json fence, stray text, or text after the object
    if not isinstance(data, dict):
        return {d: dict(v, reason="reply was not a JSON object") for d, v in errors.items()}
    out = {}
    for dim in dimensions:
        item = data.get(dim)
        verdict = str(item.get("verdict", "")).strip().lower() if isinstance(item, dict) else ""
        if verdict in VERDICTS:
            out[dim] = {"verdict": verdict, "reason": str(item.get("reason", ""))[:300]}
        else:
            out[dim] = {"verdict": "judge_error", "reason": f"missing or invalid verdict for {dim}"}
    return out


def judge_answer(llm, rubric: tuple[str, str], question: str, answer: str, trace: dict, dimensions: list[str],
                 expected_behavior: str | None = None) -> dict:
    """One judge call. Model errors become judge_error for every dimension.

    Friday fix: if the reply has no usable JSON, the judge is asked once more (MAX_FORMAT_RETRIES) with its own
    reply and a reminder to answer with JSON only. The record keeps the attempt count, both calls' usage, and a
    short excerpt of the unusable reply for diagnosis. A reply that is still unusable stays a judge_error."""
    version, text = rubric
    record = {"rubric_version": version, "dimensions": list(dimensions), "attempts": 0}
    messages = build_messages(text, question, answer, trace, dimensions, expected_behavior)
    usages, latency = [], 0.0
    for attempt in range(1 + MAX_FORMAT_RETRIES):
        record["attempts"] = attempt + 1
        try:
            response = llm.chat(messages)
        except Exception as exc:  # LLMServiceError or anything unexpected: never a pass, never retried
            record["verdicts"] = {d: {"verdict": "judge_error", "reason": f"judge call failed: {type(exc).__name__}"}
                                  for d in dimensions}
            record.update(usage=_sum_usage(usages), latency_ms=latency or getattr(exc, "latency_ms", None))
            return record
        usages.append(response.usage)
        latency += response.latency_ms or 0
        verdicts = parse_verdicts(response.content, dimensions)
        if not any(v["reason"] == "reply was not a JSON object" or v["reason"] == "empty judge reply"
                   for v in verdicts.values()):
            break
        record.setdefault("unusable_replies", []).append((response.content or "")[:300])
        messages = messages + [{"role": "assistant", "content": response.content or ""},
                               {"role": "user", "content": FORMAT_REMINDER}]
    record["verdicts"] = verdicts
    record.update(usage=_sum_usage(usages), latency_ms=round(latency, 1))
    return record


def _sum_usage(usages: list):
    """Add the usage of every judge call; None when no call reported usage."""
    reported = [u for u in usages if isinstance(u, dict)]
    if not reported:
        return None if not usages else usages[-1]
    return {k: sum(u.get(k) or 0 for u in reported) for k in reported[0] if isinstance(reported[0][k], (int, float))}


def judged_dimensions(case: dict, mode: str) -> list[str]:
    """'case': the case's own judged dimensions; 'all': all three (used for the hand-labelled sheet)."""
    if mode == "all":
        return list(JUDGED_DIMENSIONS)
    return [d for d in case.get("dimensions", []) if d in JUDGED_DIMENSIONS]


def judge_results_file(llm, results_path: Path, ids: set[str] | None = None, mode: str = "case",
                       rubric: tuple[str, str] | None = None, allow_heldout: bool = False) -> dict:
    rubric = rubric or load_rubric()
    cases = {c["id"]: c for c in json.loads(DATASET.read_text())["cases"]}
    results = json.loads(results_path.read_text())["results"]
    judged = []
    for r in results:
        case = cases.get(r["id"])
        if case is None or (ids and r["id"] not in ids):
            continue
        if case.get("split") == "heldout" and not allow_heldout:
            continue  # the held-out set is judged only on Friday
        dims = judged_dimensions(case, mode)
        if not dims:
            continue
        trace = json.loads((ROOT / r["trace_file"]).read_text())
        record = judge_answer(llm, rubric, case["question"], trace.get("final_answer") or "", trace, dims,
                              case.get("expected_behavior"))
        record.update(id=r["id"], trace_file=r["trace_file"], code_outcome=r["outcome"])
        judged.append(record)
        print(f"{r['id']}: " + "  ".join(f"{d}={v['verdict']}" for d, v in record["verdicts"].items()), flush=True)
    return {"rubric_version": rubric[0], "source_results": str(results_path.relative_to(ROOT)), "mode": mode,
            "judged": judged, "usage": usage_total(judged)}


def usage_total(judged: list[dict]) -> dict:
    reported = [j["usage"] for j in judged if isinstance(j.get("usage"), dict)]
    return {"calls": sum(j.get("attempts", 1) for j in judged), "answers": len(judged),
            "format_retries": sum(max(0, j.get("attempts", 1) - 1) for j in judged),
            "calls_with_usage": len(reported),
            "input_tokens": sum(u.get("prompt_tokens", 0) for u in reported),
            "output_tokens": sum(u.get("completion_tokens", 0) for u in reported)}


def main() -> int:
    from config import load_settings
    from services.llm_service import LLMService

    parser = argparse.ArgumentParser(description="Judge saved FundLens answers (completeness, safety, clarity)")
    parser.add_argument("--results", required=True, help="traces/evals/results_<ts>.json to judge")
    parser.add_argument("--ids", help="Comma-separated case IDs (default: every dev case in the file)")
    parser.add_argument("--dimensions", choices=("case", "all"), default="case",
                        help="case: the case's labelled dimensions; all: completeness, safety and clarity")
    parser.add_argument("--rubric", default=str(RUBRIC_PATH), help="Rubric file (default evals/judge_rubric.md)")
    parser.add_argument("--out", help="Output path (default traces/evals/judge_<ts>.json)")
    args = parser.parse_args()

    rubric = load_rubric(Path(args.rubric))
    ids = {i.strip() for i in args.ids.split(",")} if args.ids else None
    out = judge_results_file(LLMService(load_settings()), Path(args.results).resolve(), ids, args.dimensions, rubric)
    path = Path(args.out) if args.out else ROOT / "traces" / "evals" / f"judge_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    errors = sum(v["verdict"] == "judge_error" for j in out["judged"] for v in j["verdicts"].values())
    print(f"Judged {len(out['judged'])} answer(s) with rubric {out['rubric_version']}; judge errors: {errors}; "
          f"judge tokens: {out['usage']}")
    print(f"Saved to {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
