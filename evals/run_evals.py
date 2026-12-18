"""Run the golden evaluation dataset against the LangGraph agent.

    .venv/bin/python evals/run_evals.py               # the dev split (default)
    .venv/bin/python evals/run_evals.py --split heldout   # held-out split: run once, at the end of the week
    .venv/bin/python evals/run_evals.py --split all
    .venv/bin/python evals/run_evals.py --ids GD03,GD06   # exactly these cases, any split (warns on held-out)
    .venv/bin/python evals/run_evals.py --list
    .venv/bin/python evals/run_evals.py --ids GD09 --repeat 3   # run-to-run variation (live usage x3)

Requires the subAPI gateway and internet access (MFapi.in, Alpha Vantage).
Outcomes:
  PASS            all checks passed
  FAIL            the agent behaved incorrectly
  PROVIDER_ERROR  an external provider failed (subAPI, MFapi.in, Alpha Vantage) in a way the
                  case did not deliberately cause; excluded from the pass rate
Results are saved to traces/evals/results_<timestamp>.json; each run's trace to traces/<run_id>.json.

Week 3: every case has a failure_category, quality dimensions and a split (dev / heldout). The
summary prints pass counts per failure category and per dimension. --ids names cases explicitly (any
split; a warning is printed for held-out cases), otherwise --split chooses the cases (default dev).

--repeat N (1-10, default 1) runs every selected case N times. Each run is scored separately; the
summary adds per-case pass counts and latency (mean, median, min, max), and token usage only when
subAPI reported it for every run of that case. Every repeat is a full live run: N times the model
usage and provider quota (Alpha Vantage's free tier allows ~25 requests a day). With --stock-once, cases
that must call get_stock_history run only once, to protect that quota. A case is "flaky" when some of its
runs passed and some failed.

Week 3 Wednesday: cases listed in evals/trajectory_expectations.json also get trajectory checks (tool-call
count, repeated identical calls, tool order), reported in their own column. Since Week 3 Friday a failed
trajectory check also turns a code-check PASS into FAIL (evals/trajectory.py apply_trajectory); the
code-check outcome is kept as "code_outcome".
--weaken <mode> runs a deliberately broken agent (evals/weaken.py) to prove the checks can go red; its
results are saved as results_weak_<mode>_<timestamp>.json so they never mix with real baselines.
"""

import argparse
import json
import logging
import os
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))
sys.path.insert(0, str(ROOT))

from agent.graph_agent import run_graph_agent  # noqa: E402
from config import load_settings  # noqa: E402
from services.structured_logging import setup_logging  # noqa: E402
from evals.checks import code_signals, evaluate  # noqa: E402
from evals.trajectory import apply_trajectory, evaluate_trajectory  # noqa: E402
from evals.weaken import WEAKEN_MODES, weakened  # noqa: E402

DATASET = ROOT / "evals" / "golden_dataset.json"
MAX_REPEAT = 10
SPLITS = ("dev", "heldout", "all")


def select_cases(cases: list[dict], split: str, ids: str | None = None) -> list[dict]:
    """Without ids: the cases in the split (all = every case). With ids: exactly those cases, whatever their
    split (naming a case is deliberate); unknown IDs are an error."""
    if not ids:
        return [c for c in cases if split == "all" or c.get("split", "dev") == split]
    wanted = [i.strip() for i in ids.split(",") if i.strip()]
    unknown = [i for i in wanted if i not in {c["id"] for c in cases}]
    if unknown:
        raise SystemExit(f"Unknown case IDs: {', '.join(unknown)}")
    return [c for c in cases if c["id"] in set(wanted)]


def group_summary(results: list[dict], cases: dict[str, dict]) -> dict:
    """Pass counts per failure category and per quality dimension (each run counted once per label)."""
    groups = {"failure_category": {}, "dimension": {}}

    def add(kind, label, outcome):
        g = groups[kind].setdefault(label, {"runs": 0, "passed": 0, "failed": 0, "provider_errors": 0})
        g["runs"] += 1
        g[{"PASS": "passed", "FAIL": "failed"}.get(outcome, "provider_errors")] += 1

    for r in results:
        case = cases[r["id"]]
        add("failure_category", case.get("failure_category", "unlabelled"), r["outcome"])
        for dim in case.get("dimensions", []) or ["unlabelled"]:
            add("dimension", dim, r["outcome"])
    return groups


def repeat_count(value: str) -> int:
    """argparse type for --repeat: an integer from 1 to MAX_REPEAT."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--repeat must be an integer, got {value!r}") from None
    if not 1 <= number <= MAX_REPEAT:
        raise argparse.ArgumentTypeError(f"--repeat must be between 1 and {MAX_REPEAT}, got {number}")
    return number


def latency_stats(seconds: list[float]) -> dict:
    if not seconds:
        return {}
    return {"mean_s": round(statistics.fmean(seconds), 1), "median_s": round(statistics.median(seconds), 1),
            "min_s": round(min(seconds), 1), "max_s": round(max(seconds), 1)}


def token_stats(results: list[dict]) -> dict | str:
    """Mean/total tokens only if every run reported usage; never estimated."""
    totals = [r["token_usage"]["total_tokens"] for r in results if isinstance(r.get("token_usage"), dict)]
    if not results or len(totals) != len(results):
        return f"unavailable ({len(totals)} of {len(results)} runs reported usage)"
    return {"total_tokens": sum(totals), "mean_total_tokens": round(statistics.fmean(totals))}


def metric_stats(results: list[dict]) -> dict:
    """Per-run observability metrics (Week 2 Day 4) summed/compared over the runs of one case."""
    metrics = [r.get("metrics") or {} for r in results]

    def total(key):
        values = [m.get(key) for m in metrics]
        return sum(values) if values and all(isinstance(v, int) for v in values) else None

    def span(key):
        values = [m.get(key) for m in metrics if isinstance(m.get(key), int)]
        return f"{min(values)}-{max(values)}" if values and min(values) != max(values) else (values[0] if values else None)

    usage_complete = all(m.get("usage_status") == "complete" for m in metrics) and bool(metrics)
    return {
        "model_calls": span("model_calls"),
        "tool_calls": span("tool_calls"),
        "input_tokens_mean": round(statistics.fmean([m["input_tokens"] for m in metrics])) if usage_complete else None,
        "output_tokens_mean": round(statistics.fmean([m["output_tokens"] for m in metrics])) if usage_complete else None,
        "cache_hits": total("cache_hits"),
        "retries": total("retries"),
        "grounding_verified": total("grounding_verified"),
        "grounding_potential_mismatch": total("grounding_potential_mismatch"),
        "grounding_unverifiable": total("grounding_unverifiable"),
        "distinct_tool_sequences": len({json.dumps(r["actual"]["tool_sequence"]) for r in results}),
        "statuses": sorted({r["actual"]["status"] for r in results}),
    }


def summarize_repeats(results: list[dict]) -> dict:
    """Per-case and overall statistics for a --repeat run."""
    per_case = {}
    for r in results:
        per_case.setdefault(r["id"], []).append(r)
    cases = {}
    for case_id, runs in per_case.items():
        outcomes = [r["outcome"] for r in runs]
        cases[case_id] = {
            "runs": len(runs),
            "flaky": "PASS" in outcomes and "FAIL" in outcomes,
            "passed": outcomes.count("PASS"),
            "failed": outcomes.count("FAIL"),
            "provider_errors": outcomes.count("PROVIDER_ERROR"),
            "outcomes": outcomes,
            "latency": latency_stats([r["seconds"] for r in runs]),
            "tokens": token_stats(runs),
            "metrics": metric_stats(runs),
        }
    return {"cases": cases, "flaky": [c for c, v in cases.items() if v["flaky"]],
            "latency": latency_stats([r["seconds"] for r in results]), "tokens": token_stats(results)}


def summarize_trajectory(results: list[dict]) -> dict:
    """Trajectory verdicts over the runs that have them (separate from PASS/FAIL)."""
    judged = [r for r in results if r.get("trajectory")]
    failures = [{"id": r["id"], "repeat": r.get("repeat"),
                 "failed_checks": [f"{c['check']}: {c['reason']}" for c in r["trajectory"]["checks"] if not c["passed"]]}
                for r in judged if not r["trajectory"]["passed"]]
    return {"runs": len(judged), "passed": len(judged) - len(failures), "failures": failures}


def stock_case(case: dict) -> bool:
    return "get_stock_history" in case.get("must_call", [])


_JUDGE = {}


def judge_run(case: dict, result: dict) -> dict:
    """LLM-judge verdicts for one run's saved trace (the case's own judged dimensions)."""
    from evals.judge import judge_answer, judged_dimensions, load_rubric
    from services.llm_service import LLMService
    if not _JUDGE:
        _JUDGE.update(llm=LLMService(load_settings()), rubric=load_rubric())
    dims = judged_dimensions(case, "case")
    if not dims:
        return {"rubric_version": _JUDGE["rubric"][0], "dimensions": [], "verdicts": {}, "usage": None}
    trace = json.loads((ROOT / result["trace_file"]).read_text())
    return judge_answer(_JUDGE["llm"], _JUDGE["rubric"], case["question"], trace.get("final_answer") or "",
                        trace, dims, case.get("expected_behavior"))


def summarize_judge(results: list[dict]) -> dict:
    dims, version = {}, None
    for r in results:
        j = r.get("judge") or {}
        version = j.get("rubric_version", version)
        for dim, v in (j.get("verdicts") or {}).items():
            g = dims.setdefault(dim, {"pass": 0, "fail": 0, "judge_error": 0})
            g[v["verdict"]] += 1
    return {"rubric_version": version, "dimensions": dict(sorted(dims.items()))}


def run_metrics(trace) -> dict:
    """Observability numbers for one run, copied from the trace summary (no new counters)."""
    usage, execution, grounding = trace.usage or {}, trace.execution or {}, trace.grounding or {}
    return {
        "model_calls": trace.model_call_count,
        "tool_calls": trace.tool_call_count,
        "usage_status": usage.get("usage_status"),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cost_status": (usage.get("cost") or {}).get("status"),
        "cache_hits": (execution.get("cache") or {}).get("hits"),
        "retries": execution.get("retries"),
        "provider_attempts": execution.get("provider_attempts"),
        "context_peak_estimated_tokens": (trace.context or {}).get("peak_estimated_tokens"),
        "context_trim_events": (trace.context or {}).get("trim_events"),
        "grounding_status": grounding.get("status"),
        "grounding_verified": grounding.get("verified"),
        "grounding_potential_mismatch": grounding.get("potential_mismatch"),
        "grounding_unverifiable": grounding.get("unverifiable"),
    }


def run_case(case: dict, weaken: str | None = None) -> dict:
    saved_env = {k: os.environ.get(k) for k in case.get("env", {})}
    os.environ.update(case.get("env", {}))
    try:
        settings = load_settings()
        started = time.perf_counter()
        with weakened(weaken, settings) as overrides:
            result = run_graph_agent(case["question"], settings=overrides.get("settings", settings),
                                     registry=overrides.get("registry"))
        elapsed = time.perf_counter() - started
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    trace = result.trace
    verdict = evaluate(case, trace, result.final_answer)
    return apply_trajectory({
        "id": case["id"],
        "category": case["category"],
        "failure_category": case.get("failure_category"),
        "dimensions": case.get("dimensions", []),
        "split": case.get("split", "dev"),
        "question": case["question"],
        "expected_behavior": case["expected_behavior"],
        "outcome": verdict["outcome"],
        "failure_reasons": verdict["failure_reasons"],
        "checks": verdict["checks"],
        "actual": {
            "status": trace.status,
            "tool_sequence": [f"{t.name}({json.dumps(t.arguments, ensure_ascii=False)})->{t.status}" for t in trace.tool_calls],
            "model_calls": trace.model_call_count,
            "answer_excerpt": (result.final_answer or "")[:400],
        },
        "seconds": round(elapsed, 1),
        "token_usage": trace.token_usage,  # as reported by subAPI, or "unavailable"
        "metrics": run_metrics(trace),
        "code_signals": code_signals(trace, result.final_answer),
        "trajectory": evaluate_trajectory(case["id"], trace),
        **({"weaken": weaken} if weaken else {}),
        "trace_file": f"traces/{trace.run_id}.json",
    })


def main() -> int:
    parser = argparse.ArgumentParser(description="FundLens AI golden evaluation runner")
    parser.add_argument("--ids", help="Comma-separated case IDs to run (default: all)")
    parser.add_argument("--list", action="store_true", help="List cases and exit")
    parser.add_argument("--judge", action="store_true",
                        help="Also score completeness/safety/clarity with the LLM judge (one extra model call per "
                             "run). Reported separately; it does not change PASS/FAIL.")
    parser.add_argument("--split", choices=SPLITS, default="dev",
                        help="Which split to run (default dev). Run heldout only once, at the end of the week.")
    parser.add_argument("--repeat", type=repeat_count, default=1,
                        help=f"Run each selected case N times (1-{MAX_REPEAT}, default 1). "
                             "Each repeat is a live run: N times the model usage and provider quota.")
    parser.add_argument("--stock-once", action="store_true",
                        help="With --repeat: run cases that must call get_stock_history only once "
                             "(protects the Alpha Vantage free quota).")
    parser.add_argument("--weaken", choices=WEAKEN_MODES,
                        help="Proof the evals can fail: run a deliberately broken agent (see evals/weaken.py). "
                             "Never used for baselines.")
    args = parser.parse_args()
    # Warnings (failed tool calls, grounding mismatches) go to stderr as structured lines (LOG_FORMAT).
    settings = load_settings()
    setup_logging(settings.log_format, logging.WARNING, settings=settings)

    all_cases = json.loads(DATASET.read_text())["cases"]
    by_id = {c["id"]: c for c in all_cases}
    cases = select_cases(all_cases, args.split, args.ids)
    if args.list:
        for c in cases:
            print(f"{c['id']}  {c.get('split', 'dev'):<7} {c.get('failure_category', '-'):<13} "
                  f"[{c['category']}]  {c['question']}")
        print(f"{len(cases)} case(s) in split {args.split!r}")
        return 0
    heldout = [c["id"] for c in cases if c.get("split") == "heldout"]
    if args.ids and heldout and args.split != "heldout":
        print(f"Warning: held-out case(s) selected by --ids: {', '.join(heldout)}. The held-out set is meant to "
              "be run once, at the end of the week.")
    print(f"Cases: {'--ids' if args.ids else 'split ' + args.split} ({len(cases)} case(s))\n")

    if args.weaken:
        print(f"WEAKENED AGENT ({args.weaken}): these results only show whether the checks catch a broken "
              "agent. They are not a baseline.\n")
    runs_of = {c["id"]: 1 if args.stock_once and stock_case(c) else args.repeat for c in cases}
    if args.stock_once and args.repeat > 1:
        once = [c for c, n in runs_of.items() if n == 1]
        print(f"Note: --stock-once: {', '.join(once) or 'no case'} run once (Alpha Vantage quota). "
              f"Total live runs: {sum(runs_of.values())}.\n")
    if args.repeat > 1:
        print(f"Note: --repeat {args.repeat} runs {len(cases)} case(s) {args.repeat} times each "
              f"({len(cases) * args.repeat} live agent runs). This uses about {args.repeat}x the subAPI model "
              "usage and MFapi.in / Alpha Vantage requests of a single run.\n")

    results = []
    for case in cases:
        for repetition in range(1, runs_of[case["id"]] + 1):
            label = case["id"] if args.repeat == 1 else f"{case['id']} #{repetition}"
            print(f"{label} ... ", end="", flush=True)
            r = run_case(case, args.weaken) if args.weaken else run_case(case)
            if args.judge:
                r["judge"] = judge_run(case, r)
            if args.repeat > 1:
                r["repeat"] = repetition
            results.append(apply_trajectory(r))
            print(f"{r['outcome']:<14} {r['seconds']:>5}s  tools={len(r['actual']['tool_sequence'])}  "
                  f"model_calls={r['actual']['model_calls']}  ({case['category']})")

    passed = sum(r["outcome"] == "PASS" for r in results)
    failed = sum(r["outcome"] == "FAIL" for r in results)
    provider = sum(r["outcome"] == "PROVIDER_ERROR" for r in results)
    scored = passed + failed
    rate = f"{passed / scored * 100:.1f}%" if scored else "n/a"
    verified = f"{scored}/{len(results)} cases ({provider} not verified: provider errors)"

    for r in results:
        if r["outcome"] != "PASS":
            run_label = r["id"] + (f" #{r['repeat']}" if "repeat" in r else "")
            print(f"\n--- {r['outcome']}: {run_label} — {r['question']}")
            print(f"Expected: {r['expected_behavior']}")
            print(f"Actual:   status={r['actual']['status']}; tools={r['actual']['tool_sequence']}")
            print(f"Answer:   {r['actual']['answer_excerpt'][:300]!r}")
            print("Reasons:  " + "\n          ".join(r["failure_reasons"]))
            print(f"Trace:    {r['trace_file']}")

    print("\n" + "=" * 40)
    print(f"Total tests:     {len(results)}")
    print(f"Passed:          {passed}")
    print(f"Failed:          {failed}")
    print(f"Provider errors: {provider} (excluded from pass rate)")
    print(f"Pass rate:       {rate} (of verified cases)")
    print(f"Verified:        {verified}")
    print("=" * 40)

    groups = group_summary(results, by_id)
    judge_summary = summarize_judge(results) if args.judge else None
    if judge_summary:
        print(f"\nLLM judge (rubric {judge_summary['rubric_version']}; reported separately, not part of PASS/FAIL):")
        for dim, g in judge_summary["dimensions"].items():
            print(f"  {dim:<14} {g['pass']}/{g['pass'] + g['fail']} pass" + (f"  ({g['judge_error']} judge errors)"
                                                                          if g["judge_error"] else ""))
    for kind, title in (("failure_category", "Per failure category"), ("dimension", "Per quality dimension")):
        print(f"\n{title} (passed / verified runs):")
        for label, g in sorted(groups[kind].items()):
            verified_runs = g["passed"] + g["failed"]
            print(f"  {label:<14} {g['passed']}/{verified_runs}" + (f"  ({g['provider_errors']} provider errors)"
                                                                     if g["provider_errors"] else ""))

    trajectory_summary = summarize_trajectory(results)
    if trajectory_summary["runs"]:
        print(f"\nTrajectory checks (counted in PASS/FAIL): {trajectory_summary['passed']}/"
              f"{trajectory_summary['runs']} runs passed")
        for f in trajectory_summary["failures"]:
            label = f["id"] + (f" #{f['repeat']}" if f["repeat"] else "")
            print(f"  {label:<9} " + "; ".join(f["failed_checks"]))

    repeat_summary = None
    if args.repeat > 1:
        repeat_summary = summarize_repeats(results)
        print(f"\nPer case over {args.repeat} runs (each run scored separately):")
        for case_id, c in repeat_summary["cases"].items():
            lat = c["latency"]
            tokens = c["tokens"] if isinstance(c["tokens"], str) else f"mean {c['tokens']['mean_total_tokens']} tokens"
            print(f"  {case_id:<6} passed {c['passed']}/{c['runs']}{'  FLAKY' if c['flaky'] else ''}  failed {c['failed']}  "
                  f"provider errors {c['provider_errors']}  latency mean {lat['mean_s']}s median {lat['median_s']}s "
                  f"min {lat['min_s']}s max {lat['max_s']}s  {tokens}")
            m = c["metrics"]
            print(f"         model calls {m['model_calls']}  tool calls {m['tool_calls']}  "
                  f"input/output tokens (mean) {m['input_tokens_mean']}/{m['output_tokens_mean']}  "
                  f"cache hits {m['cache_hits']}  retries {m['retries']}  grounding verified "
                  f"{m['grounding_verified']} mismatch {m['grounding_potential_mismatch']} unverifiable "
                  f"{m['grounding_unverifiable']}  distinct tool sequences {m['distinct_tool_sequences']}")
        print(f"Flaky cases (some runs passed, some failed): {', '.join(repeat_summary['flaky']) or 'none'} "
              f"— {args.repeat} runs per case is a small sample, not a reliability estimate.")
        lat = repeat_summary["latency"]
        print(f"All runs: latency mean {lat['mean_s']}s, median {lat['median_s']}s, min {lat['min_s']}s, "
              f"max {lat['max_s']}s; tokens: {repeat_summary['tokens']}")

    out_dir = ROOT / "traces" / "evals"
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"results_weak_{args.weaken}_" if args.weaken else "results_"
    out = out_dir / f"{prefix}{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps({"summary": {"total": len(results), "passed": passed, "failed": failed,
                                           "provider_errors": provider, "pass_rate": rate,
                                           "verified": verified, "split": args.split,
                                           "groups": groups,
                                           **({"weaken": args.weaken} if args.weaken else {}),
                                           **({"trajectory": trajectory_summary}
                                              if trajectory_summary["runs"] else {}),
                                           **({"judge": judge_summary} if judge_summary else {}),
                                           **({"repeat": args.repeat, "repeat_summary": repeat_summary}
                                              if repeat_summary else {})},
                               "results": results}, indent=2, ensure_ascii=False))
    print(f"Results saved to {out.relative_to(ROOT)}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
