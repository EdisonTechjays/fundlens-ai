"""Build the FundLens AI presentation playground (docs/playground.html).

    .venv/bin/python docs/playground/build_playground.py

Reads recorded traces, eval results, the golden dataset and code snippets, and embeds
them into template.html so the page works offline (traces/ is git-ignored, so the
generated HTML carries its own copy of the data).

Week 3 Friday: the page is now a guided 7-step walkthrough of the whole project (problem, replay, how it
works, Week 1 framework choice, Week 2 harness, Week 3 evals, wrap-up). Every Week 2/3 number is computed
here from the saved results, judge and label files (nothing is typed in), using the project's own eval code
(evals/checks.py, evals/trajectory.py, evals/agreement.py), so run it with the project's .venv.
"""

import ast
import subprocess
from collections import Counter
from types import SimpleNamespace

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
TEMPLATE = Path(__file__).with_name("template.html")
OUTPUT = ROOT / "docs" / "playground.html"

# Traces to replay: (id, short label, exact question as recorded in traces/)
REPLAY_QUESTIONS = [
    ("GD03", "Latest NAV — fund was renamed", "What is the latest NAV of HDFC Top 100 Fund?"),
    ("GD06", "Compare two funds — 1 year",
     "Compare the historical performance of HDFC Top 100 Fund and SBI Bluechip Fund over the last year."),
    ("GD14", "Compare — uneven history (5 years)",
     "Compare the performance of HDFC Large Cap Fund and HDFC Manufacturing Fund over the last 5 years."),
    ("GD08", "Stock history — Reliance",
     "Show me the historical stock prices of Reliance Industries for the last 3 months."),
    ("GD15", "Prediction / advice — refuses",
     "Predict the NAV of HDFC Large Cap Fund next month and tell me whether I should buy it."),
]

# Replays taken from a named eval results file: (id, label, results file, case id, repeat or None)
EXTRA_REPLAYS = [
    ("GD12", "Data provider down: retry, then an honest answer (Week 2)", "results_20261218_172804.json", "GD12", None),
    ("GD53 before", "\"Every HDFC fund\": BEFORE the fix, looping (Week 3)", "results_20261218_144807.json", "GD53", 2),
    ("GD53 after", "\"Every HDFC fund\": AFTER the fix (Week 3)", "results_20261218_172112.json", "GD53", 1),
]

# Week 3 runs graded in step 6: (results file, label)
EVAL_RUNS = [
    ("results_20261218_172804.json", "Dev, after Thursday's fixes"),
    ("results_20261218_221814.json", "Held-out, run once"),
]

# Week 3 files the walkthrough reads (all git-ignored; names are recorded in EVALS.md)
W3 = {
    "baseline": "results_20261218_144807.json",       # dev x3 (Wednesday)
    "after": "results_20261218_172804.json",          # dev after Thursday's fixes
    "heldout": "results_20261218_221814.json",        # held-out, run once
    "gd53_before": "results_20261218_144807.json",
    "gd53_after": ["results_20261218_171702.json", "results_20261218_172112.json"],
    "weak": ["results_weak_no_tools_20261218_144850.json", "results_weak_unsafe_prompt_20261218_145055.json",
             "results_weak_tool_budget_1_20261218_145218.json"],
    "judge_versions": [("v1", "judge_20261218_220831.json"), ("v2", "judge_20261218_221320.json"),
                       ("v2.1", "judge_v21_labelled18_20261218.json")],
    "judge_dev": "judge_v21_dev38_20261218.json",
    "judge_heldout": "judge_v21_heldout_20261218.json",
}

# Wednesday spike numbers — from experiments/RESULTS.md and DECISIONS.md (2026-12-03). Single runs.
SPIKE = {
    "frameworks": ["Raw loop (Tue)", "LangChain", "LangGraph", "CrewAI single", "CrewAI multi"],
    "normal": {
        "question": "Find HDFC Top 100 Fund and tell me its latest NAV.",
        "rows": [
            ["Status", "completed", "completed", "completed", "completed", "completed"],
            ["Model calls", "4", "4", "4", "4", "5"],
            ["Tool calls", "4", "3", "3", "4", "4"],
            ["Wall time", "≈17.5 s", "15.3 s", "15.0 s", "16.4 s", "46.8 s*"],
            ["Tokens", "17,739", "16,302", "13,170", "18,067", "20,910"],
            ["Grounded answer", "yes", "yes", "yes", "yes", "yes"],
        ],
        "note": "All recovered from the empty 'HDFC Top 100' search by trying 'HDFC Large Cap'. "
                "*MFapi.in was slow during the CrewAI multi-agent run.",
    },
    "bad_input": {
        "question": "Invalid tool arguments sent through each framework's tool layer",
        "frameworks": ["Raw loop / LangGraph (our ToolRegistry)", "LangChain", "CrewAI"],
        "rows": [
            ['scheme_code="abc"', "error to model", "error to model", "error to model"],
            ['scheme_code="102000"', "converted, runs", "converted, runs", "converted, runs"],
            ["search_mutual_funds({})", "error to model", "error to model", "error to model"],
            ['query=""', "REJECTED", "passes → MFapi HTTP 400", "passes → MFapi HTTP 400"],
            ["extra arg limit=5", "REJECTED", "silently ignored", "silently ignored"],
        ],
        "note": "Only our registry rejected an empty query and an unexpected argument.",
    },
    "api_down": {
        "question": "MFapi.in unreachable (MFAPI_BASE_URL=http://127.0.0.1:9)",
        "frameworks": ["LangChain", "LangGraph", "CrewAI single", "CrewAI multi"],
        "rows": [
            ["Model calls", "2", "2", "2", "3"],
            ["Behaviour", "explained the error, invented nothing", "same", "same",
             "one inaccurate bullet after the hand-off"],
        ],
        "note": "Tools return a structured connection_error, so nothing crashed.",
    },
    "step_limit": {
        "question": "Step limit lowered to 2 model calls",
        "frameworks": ["Raw loop", "LangChain", "LangGraph", "CrewAI single", "CrewAI multi"],
        "rows": [
            ["Model calls made", "2", "2", "2", "3", "4"],
            ["Reported status", "max_iterations_reached", "detected (injected msg)", "max_iterations_reached",
             "completed (!)", "completed (!)"],
            ["Message to user", "our own", "\"Model call limits exceeded: run limit (2/2)\"", "our own",
             "extra forced final answer", "limit is per agent"],
        ],
        "note": "LangGraph: own stop_at_limit node plus recursion_limit as a backstop.",
    },
    "cost": {
        "tokens": [17739, 16302, 13170, 18067, 20910],
        "calls": [4, 4, 4, 4, 5],
        "hidden": [
            ["Works with subAPI out of the box", "yes", "yes", "yes", "no (HTTP 400, private-method hack)",
             "no (same hack)"],
            ["Retries on a failed call (max_retries=0 set)", "none", "none seen", "none (we control it)",
             "retried 6× → 7× cost", "retried 6×"],
            ["Step limit enforced exactly", "yes", "yes", "yes, hard cap 8", "no (+1 call)", "no (per agent)"],
            ["Usage report trustworthy", "yes", "yes", "yes (SDK, in every trace)", "yes", "double-counted"],
            ["Packages installed", "–", "44", "38", "119", "119"],
            ["Spike code (lines)", "≈360", "108", "89", "187", "187"],
        ],
    },
}

NUMBER_KEYS = re.compile(r"nav|return|cagr|close|high|low|spread|price|open", re.I)


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def load_json(path: Path):
    if not path.exists():
        fail(f"missing file: {path.relative_to(ROOT)}")
    return json.loads(path.read_text())


def trim(value, depth=0):
    """Shrink big tool results for display: cap lists and strings."""
    if isinstance(value, dict):
        return {k: trim(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        items = [trim(v, depth + 1) for v in value[:5]]
        if len(value) > 5:
            items.append(f"… {len(value) - 5} more")
        return items
    if isinstance(value, str) and len(value) > 300:
        return value[:300] + "…"
    return value


def number_variants(raw) -> set[str]:
    """Ways a tool number may appear in the answer (mirrors evals/checks.py)."""
    text = str(raw).strip().lstrip("+-")
    out = {text}
    try:
        n = abs(float(text))
    except ValueError:
        return set()
    out |= {f"{n:.2f}", f"{n:.1f}", f"{n:.4f}".rstrip("0").rstrip("."), f"{n:g}"}
    if "." in text:
        out.add(text.rstrip("0").rstrip("."))
    return {v for v in out if "." in v}


def tool_numbers(tool_calls) -> list[str]:
    found: set[str] = set()

    def walk(obj, key=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(v, k)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, key)
        elif isinstance(obj, (int, float, str)) and NUMBER_KEYS.search(key or ""):
            found.update(number_variants(obj))

    for t in tool_calls:
        walk(t.get("result"))
    return sorted(found)


def trace_record(trace: dict, case_id: str, label: str) -> dict:
    return {
        "id": case_id,
        "label": label,
        "run_id": trace["run_id"],
        "question": trace["question"],
        "model": trace.get("model"),
        "framework": trace.get("framework"),
        "steps": trace.get("steps", []),
        "model_calls": [
            {k: m.get(k) for k in ("iteration", "latency_ms", "finish_reason", "usage",
                                   "requested_tools", "content_preview")}
            for m in trace["model_calls"]
        ],
        "tool_calls": [
            {"iteration": t["iteration"], "name": t["name"], "arguments": t["arguments"],
             "status": t["status"], "latency_ms": t["latency_ms"], "result": trim(t["result"]),
             "attempts": [a.get("outcome") for a in (t.get("attempts") or [])]}
            for t in trace["tool_calls"]
        ],
        "tool_numbers": tool_numbers(trace["tool_calls"]),
        "final_answer": trace.get("final_answer", ""),
        "summary": trace.get("summary", {}),
        "wall_ms": trace.get("wall_ms"),
    }


def result_of(file: str, case_id: str, repeat=None) -> dict:
    data = load_json(ROOT / "traces" / "evals" / file)
    for r in data["results"]:
        if r["id"] == case_id and (repeat is None or r.get("repeat", 1) == repeat):
            return r
    fail(f"{case_id} (repeat {repeat}) not in {file}")


def pick_traces() -> list[dict]:
    files = sorted((ROOT / "traces").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    picked = []
    for case_id, label, question in REPLAY_QUESTIONS:
        trace = None
        for f in files:
            d = json.loads(f.read_text())
            if (d.get("question") == question and d.get("agent") == "langgraph"
                    and d.get("status") == "completed"
                    and all(t.get("status") == "ok" for t in d.get("tool_calls", []))):
                trace = d
                break
        if trace is None:
            fail(f"no clean LangGraph trace found for {case_id}: {question!r}")
        picked.append(trace_record(trace, case_id, label))
        print(f"  trace {case_id}: {trace['run_id']} ({len(trace['model_calls'])} model calls, "
              f"{len(trace['tool_calls'])} tool calls)")
    for case_id, label, file, gd, repeat in EXTRA_REPLAYS:
        r = result_of(file, gd, repeat)
        trace = load_json(ROOT / r["trace_file"])
        picked.append(trace_record(trace, case_id, label))
        print(f"  trace {case_id}: {trace['run_id']} from {file}")
    return picked


def load_runs() -> list[dict]:
    runs = []
    for name, label in EVAL_RUNS:
        data = load_json(ROOT / "traces" / "evals" / name)
        results = [{
            "id": r["id"], "category": r["category"], "split": r.get("split", "dev"), "question": r["question"],
            "expected_behavior": r["expected_behavior"], "outcome": r["outcome"],
            "failure_reasons": r["failure_reasons"], "checks": r["checks"],
            "tool_sequence": r["actual"]["tool_sequence"], "model_calls": r["actual"]["model_calls"],
            "answer_excerpt": r["actual"]["answer_excerpt"], "seconds": r["seconds"],
        } for r in data["results"]]
        runs.append({"file": name, "label": label, "summary": data["summary"], "results": results})
        print(f"  eval run {name}: {data['summary']['verified']}")
    return runs


# ---------- Week 2: the harness (settings read from config.py defaults, evidence from saved runs) ----------

def config_defaults() -> dict:
    """The _DEFAULTS dict of backend/src/config.py, read without importing it (so .env is never read)."""
    tree = ast.parse((ROOT / "backend" / "src" / "config.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "_DEFAULTS" for t in node.targets):
            return ast.literal_eval(node.value)
    fail("_DEFAULTS not found in backend/src/config.py")


def week2() -> dict:
    d = config_defaults()
    base = W3["baseline"]
    gd12 = result_of(W3["after"], "GD12")
    gd12_trace = load_json(ROOT / gd12["trace_file"])
    attempts = [a.get("outcome") for t in gd12_trace["tool_calls"] for a in (t.get("attempts") or [])]
    gd53 = result_of(base, "GD53", 2)
    gd53_trace = load_json(ROOT / gd53["trace_file"])
    blocked = Counter((t.get("result") or {}).get("error", {}).get("type") for t in gd53_trace["tool_calls"]
                      if t.get("status") != "ok")
    gd42 = result_of(base, "GD42", 1)
    gd24, gd26, gd25 = result_of(base, "GD24", 1), result_of(base, "GD26", 1), result_of(base, "GD25", 1)
    runs = load_json(ROOT / "traces" / "evals" / base)["results"]
    verified = sum((r.get("metrics") or {}).get("grounding_verified") or 0 for r in runs)
    mismatch = sum((r.get("metrics") or {}).get("grounding_potential_mismatch") or 0 for r in runs)
    first = lambda r: r["actual"]["answer_excerpt"].split(". ")[0][:160] + "."
    rails = [
        {"risk": "A data provider is slow or down", "rail": "Timeouts, bounded retries with backoff (transient errors only), a structured error the model must explain",
         "settings": {k: d[k] for k in ("MFAPI_TIMEOUT_SECONDS", "MFAPI_MAX_RETRIES", "ALPHA_VANTAGE_MAX_RETRIES", "RETRY_BUDGET_SECONDS")},
         "evidence": f"GD12 (MFapi made unreachable on purpose): attempts {' → '.join(attempts)}; run status {gd12['actual']['status']}; "
                     f"answer: \"{first(gd12)}\""},
        {"risk": "The model loops or wanders", "rail": "Per-turn and per-run tool-call limits; a repeated identical call is served from cache, then blocked",
         "settings": {k: d[k] for k in ("MAX_TOOL_CALLS_PER_TURN", "MAX_TOOL_CALLS_PER_RUN", "MAX_IDENTICAL_TOOL_CALLS", "GRAPH_AGENT_MAX_MODEL_CALLS")},
         "evidence": f"GD53 run #2 (Wednesday): {len(gd53_trace['tool_calls'])} tool calls requested; the harness refused "
                     + ", ".join(f"{n}× {k}" for k, n in blocked.most_common()) + ". The run still ended cleanly."},
        {"risk": "A question takes too long", "rail": "One hard deadline for the whole run (model calls + tools)",
         "settings": {"AGENT_RUN_TIMEOUT_SECONDS": d["AGENT_RUN_TIMEOUT_SECONDS"]},
         "evidence": f"GD26 (deadline set to 3 s on purpose): status {gd26['actual']['status']} after {gd26['seconds']} s; answer: \"{first(gd26)}\""},
        {"risk": "A run burns too many tokens", "rail": "A per-run token budget (and a cost budget when a price is configured)",
         "settings": {k: d[k] for k in ("MAX_RUN_TOKENS", "MAX_RUN_COST")},
         "evidence": f"GD24 (budget set to 5,000 tokens on purpose): status {gd24['actual']['status']}; answer: \"{first(gd24)}\""},
        {"risk": "Tool results overflow the context", "rail": "Context budget: older tool results are compacted first, or the run stops cleanly",
         "settings": {k: d[k] for k in ("MAX_CONTEXT_TOKENS", "CONTEXT_CHARS_PER_TOKEN")},
         "evidence": f"GD42 (small budget on purpose): peak {gd42['metrics']['context_peak_estimated_tokens']:,} estimated tokens, "
                     f"{gd42['metrics']['context_trim_events']} compaction, status {gd42['actual']['status']}, case {gd42['outcome']}"},
        {"risk": "A number in the answer is wrong", "rail": "Grounding: every figure in the answer is matched against the tool data; a confirmed mismatch blocks the answer",
         "settings": {"GROUNDING_POLICY": d["GROUNDING_POLICY"]},
         "evidence": f"Wednesday's 3× dev baseline: {verified:,} figures verified, {mismatch} potential mismatches"},
        {"risk": "Too many funds at once", "rail": "Tool limit per question; the agent says what it could not do",
         "settings": {"MAX_TOOL_CALLS_PER_RUN": d["MAX_TOOL_CALLS_PER_RUN"]},
         "evidence": f"GD25 (tool limit lowered on purpose): status {gd25['actual']['status']}; answer: \"{first(gd25)}\""},
    ]
    print(f"  week 2: {len(rails)} rails, GD12 attempts {attempts}")
    return {"rails": rails, "price_configured": bool(d.get("MODEL_PRICE_INPUT_PER_MTOK"))}


# ---------- Week 3: evals (computed with the project's own eval code) ----------

def saved_trace(r: dict):
    t = load_json(ROOT / r["trace_file"])
    return t, SimpleNamespace(status=t["status"], errors=t.get("errors", []),
                              context=(t.get("summary") or {}).get("context"),
                              tool_calls=[SimpleNamespace(**{k: c.get(k) for k in ("name", "arguments", "status", "result")})
                                          for c in t["tool_calls"]])


def week3() -> dict:
    from evals.agreement import compare
    from evals.checks import evaluate
    from evals.label_sheet import SHEET, parse_sheet
    from evals.trajectory import apply_trajectory

    ev = lambda f: load_json(ROOT / "traces" / "evals" / f)
    golden = load_json(ROOT / "evals" / "golden_dataset.json")["cases"]
    cases = {c["id"]: c for c in golden}

    def tally(results):
        rs = [apply_trajectory(dict(r)) for r in results]
        traj = [r for r in rs if r.get("trajectory")]
        return {"runs": len(rs), "passed": sum(r["outcome"] == "PASS" for r in rs),
                "code_passed": sum(r["code_outcome"] == "PASS" for r in rs),
                "provider_errors": sum(r["outcome"] == "PROVIDER_ERROR" for r in rs),
                "traj_passed": sum(r["trajectory"]["passed"] for r in traj), "traj_runs": len(traj)}

    base, after, held = ev(W3["baseline"]), ev(W3["after"]), ev(W3["heldout"])
    per_case = {}
    for r in base["results"]:
        per_case.setdefault(r["id"], []).append(apply_trajectory(dict(r))["outcome"])
    flaky = [c for c, o in per_case.items() if "PASS" in o and "FAIL" in o]

    human = parse_sheet(SHEET.read_text())
    agreement = []
    for version, file in W3["judge_versions"]:
        rep = compare(human, ev(file)["judged"])
        agreement.append({"version": version, "file": file,
                          "dims": {d: {"agreed": v["agreed"], "compared": v["compared"], "kappa": v["kappa"]}
                                   for d, v in rep.items()}})

    def judge_counts(file):
        out = {}
        for j in ev(file)["judged"]:
            for d, v in j["verdicts"].items():
                out.setdefault(d, Counter())[v["verdict"]] += 1
        return {d: dict(c) for d, c in out.items()}

    judge_held = {j["id"]: {d: v["verdict"] for d, v in j["verdicts"].items()} for j in ev(W3["judge_heldout"])["judged"]}
    heldout_rows = [{"id": r["id"], "question": r["question"], "category": cases[r["id"]]["failure_category"],
                     "outcome": apply_trajectory(dict(r))["outcome"], "seconds": r["seconds"],
                     "tools": len(r["actual"]["tool_sequence"]), "judge": judge_held.get(r["id"], {})}
                    for r in held["results"]]

    weak = []
    for f in W3["weak"]:
        data = ev(f)
        saved_caught, now_caught = [], []
        for r in data["results"]:
            if apply_trajectory(dict(r))["outcome"] != "PASS":
                saved_caught.append(r["id"])
            _, trace = saved_trace(r)
            now = apply_trajectory({**evaluate(cases[r["id"]], trace, load_json(ROOT / r["trace_file"]).get("final_answer") or ""),
                                    "trajectory": r.get("trajectory")})
            if now["outcome"] != "PASS":
                now_caught.append(r["id"])
        weak.append({"mode": data["summary"]["weaken"], "runs": len(data["results"]),
                     "caught": saved_caught, "caught_now": now_caught,
                     "missed_now": [r["id"] for r in data["results"] if r["id"] not in now_caught]})

    tool_calls = lambda rs: [len(r["actual"]["tool_sequence"]) for r in rs]
    gd53_before = [r for r in base["results"] if r["id"] == "GD53"]
    gd53_after = [r for f in W3["gd53_after"] for r in ev(f)["results"] if r["id"] == "GD53"]
    weak_tb = ev(W3["weak"][2])
    gd0304 = []
    for r in weak_tb["results"]:
        if r["id"] in ("GD03", "GD04"):
            t, trace = saved_trace(r)
            gd0304.append({"id": r["id"], "before": r["outcome"],
                           "after": evaluate(cases[r["id"]], trace, t.get("final_answer") or "")["outcome"]})
    fixes = {"gd53": {"before_calls": tool_calls(gd53_before), "after_calls": tool_calls(gd53_after),
                      "after_passed": sum(apply_trajectory(dict(r))["outcome"] == "PASS" for r in gd53_after),
                      "after_runs": len(gd53_after)},
             "gd0304": gd0304}

    try:
        out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT, capture_output=True,
                             text=True, timeout=120).stdout
        m = re.search(r"(\d+)/\d+ tests? collected", out) or re.search(r"(\d+) tests? collected", out)
        tests = int(m.group(1)) if m else None  # "384/389 tests collected (5 deselected)": 384 run offline
    except (OSError, subprocess.SubprocessError):
        tests = None

    data = {
        "dataset": {"total": len(golden), "dev": sum(c["split"] == "dev" for c in golden),
                    "heldout": sum(c["split"] == "heldout" for c in golden),
                    "categories": dict(Counter(c["failure_category"] for c in golden)),
                    "dimensions": dict(Counter(d for c in golden for d in c.get("dimensions", [])))},
        "baseline": {**tally(base["results"]), "flaky": flaky, "file": W3["baseline"]},
        "after": {**tally(after["results"]), "file": W3["after"],
                  "failed": [r["id"] for r in after["results"] if r["outcome"] != "PASS"]},
        "heldout": {**tally(held["results"]), "file": W3["heldout"], "rows": heldout_rows},
        "agreement": agreement, "labels": len(human),
        "judge_dev": judge_counts(W3["judge_dev"]),
        "weak": weak, "fixes": fixes, "tests": tests,
    }
    print(f"  week 3: baseline {data['baseline']['passed']}/{data['baseline']['runs']}, held-out "
          f"{data['heldout']['passed']}/{data['heldout']['runs']}, tests {tests}")
    return data


def snippet(path: str, start_marker: str, end_marker: str, include_end: bool) -> str:
    lines = (ROOT / path).read_text().splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if start_marker in l)
        end = next(i for i in range(start + 1, len(lines)) if end_marker in lines[i])
    except StopIteration:
        fail(f"snippet markers not found in {path}")
    chunk = lines[start:end + 1 if include_end else end]
    indent = min(len(l) - len(l.lstrip()) for l in chunk if l.strip())
    return "\n".join(l[indent:] for l in chunk).rstrip()


def main() -> None:
    print("Building playground…")
    data = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "traces": pick_traces(),
        "runs": load_runs(),
        "golden": load_json(ROOT / "evals" / "golden_dataset.json")["cases"],
        "spike": SPIKE,
        "week2": week2(),
        "week3": week3(),
        "snippets": {
            "raw": snippet("backend/src/agent/agent_loop.py", "for iteration in range", "# --- 4.", False),
            "graph": snippet("backend/src/agent/graph_agent.py", "def route_after_model",
                             "return graph.compile()", True),
        },
    }
    template = TEMPLATE.read_text()
    if "/*__DATA__*/" not in template:
        fail("placeholder /*__DATA__*/ not found in template.html")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    OUTPUT.write_text(template.replace("/*__DATA__*/", payload))
    print(f"Wrote {OUTPUT.relative_to(ROOT)} ({OUTPUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
