"""Week 3 baseline report: the "before" numbers that Thursday's improvements are measured against.

    .venv/bin/python evals/baseline.py --results traces/evals/results_<ts>.json [more files ...]
        [--judge traces/evals/judge_<ts>.json] [--out evals/reports/baseline_<date>.md]

Reads saved eval results (normally the 3x dev run) and writes a Markdown report: pass rates per quality
dimension and failure category, per-case k-of-n and flaky cases, trajectory failures, LLM-judge scores
(only if a judge file is given), tokens and latency. Cost is shown only when the traces carry a cost
estimate (a model price is configured); otherwise it says so. Nothing is estimated here, no live call
is made, and weakened-agent or held-out results are refused (a baseline is a dev-split measurement).
"""

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evals.trajectory import apply_trajectory  # noqa: E402

REPORTS = ROOT / "evals" / "reports"


def load_runs(paths: list[Path]) -> list[dict]:
    runs = []
    for path in paths:
        data = json.loads(path.read_text())
        if data["summary"].get("weaken"):
            raise SystemExit(f"{path.name} is a weakened-agent run, not a baseline")
        for r in data["results"]:
            if r.get("split", "dev") != "dev":
                raise SystemExit(f"{path.name} contains held-out case {r['id']}; a baseline uses dev only")
            runs.append(apply_trajectory(r))  # Week 3 Friday: trajectory counts in PASS/FAIL
    return runs


def rate(passed: int, verified: int) -> str:
    return f"{passed}/{verified} ({passed / verified * 100:.0f}%)" if verified else "n/a"


def grouped(runs: list[dict], key) -> dict[str, Counter]:
    groups = defaultdict(Counter)
    for r in runs:
        for label in key(r):
            groups[label][r["outcome"]] += 1
    return dict(sorted(groups.items()))


def cost_line(runs: list[dict]) -> str:
    costs, currency = [], None
    for r in runs:
        trace_path = ROOT / r.get("trace_file", "")
        if not trace_path.is_file():
            return "not available (trace files missing)"
        cost = ((json.loads(trace_path.read_text()).get("summary") or {}).get("usage") or {}).get("cost") or {}
        if cost.get("status") != "estimate":
            return f"not shown: {cost.get('reason', 'no cost estimate in the traces')} (no price is assumed)"
        costs.append(cost["estimated_cost"])
        currency = cost.get("currency", currency)
    return f"estimated {sum(costs):.4f} {currency or ''} total, {statistics.fmean(costs):.4f} per run".strip()


def judge_section(judge_file: Path | None) -> list[str]:
    if not judge_file:
        return ["Not included (no judge file given). The judge is reported only after its agreement with "
                "hand labels is measured (EVALS.md §6)."]
    data = json.loads(judge_file.read_text())
    lines = [f"Rubric {data.get('rubric_version')}; from `{judge_file.name}`. Reported separately from PASS/FAIL.", "",
             "| Dimension | Judge pass | Judge errors |", "|---|---|---|"]
    counts = defaultdict(Counter)
    for item in data.get("judged", []):
        for dim, v in (item.get("verdicts") or {}).items():
            counts[dim][v["verdict"]] += 1
    for dim, c in sorted(counts.items()):
        lines.append(f"| {dim} | {rate(c['pass'], c['pass'] + c['fail'])} | {c['judge_error']} |")
    return lines


def build_report(runs: list[dict], sources: list[str], judge_file: Path | None = None) -> str:
    outcomes = Counter(r["outcome"] for r in runs)
    verified = outcomes["PASS"] + outcomes["FAIL"]
    per_case = defaultdict(list)
    for r in runs:
        per_case[r["id"]].append(r["outcome"])
    n_max = max(len(v) for v in per_case.values())
    flaky = [c for c, o in per_case.items() if "PASS" in o and "FAIL" in o]
    always_fail = [c for c, o in per_case.items() if "FAIL" in o and "PASS" not in o]
    out = [f"# Baseline report — {date.today().isoformat()}", "",
           f"Source: {', '.join(f'`{s}`' for s in sources)}. Dev split only; {len(per_case)} cases, "
           f"{len(runs)} runs (up to {n_max} per case).",
           f"Small sample: {n_max} runs per case shows run-to-run variation; it is not a reliability estimate.", "",
           "## Overall", "",
           f"- Pass rate: **{rate(outcomes['PASS'], verified)}** of verified runs "
           f"({outcomes['PROVIDER_ERROR']} provider-error runs excluded)",
           f"- Cases failing every run: {', '.join(always_fail) or 'none'}",
           f"- Flaky cases (some runs pass, some fail): {', '.join(flaky) or 'none'}", ""]
    for title, key in (("Per quality dimension", lambda r: r.get("dimensions") or []),
                       ("Per failure category", lambda r: [r.get("failure_category") or "-"])):
        out += [f"## {title}", "", "| Group | Passed / verified runs | Failed runs | Provider errors |", "|---|---|---|---|"]
        for label, c in grouped(runs, key).items():
            out.append(f"| {label} | {rate(c['PASS'], c['PASS'] + c['FAIL'])} | {c['FAIL']} | {c['PROVIDER_ERROR']} |")
        out.append("")
    fail_by_cat = Counter(r.get("failure_category") for r in runs if r["outcome"] == "FAIL")
    out += ["## Biggest failure categories (input to Thursday)", ""]
    out += [f"{i}. {cat}: {n} failed run(s)" for i, (cat, n) in enumerate(fail_by_cat.most_common(), 1)] or ["No failed runs."]
    out += ["", "## Per case", "", "| Case | Category | Passed | Outcomes |", "|---|---|---|---|"]
    category = {r["id"]: r.get("failure_category") for r in runs}
    for case_id, o in sorted(per_case.items()):
        out.append(f"| {case_id} | {category[case_id]} | {o.count('PASS')}/{len(o)}"
                   f"{' flaky' if case_id in flaky else ''} | {' '.join(o)} |")
    traj = [r for r in runs if r.get("trajectory")]
    traj_fail = [r for r in traj if not r["trajectory"]["passed"]]
    out += ["", "## Trajectory checks (counted in PASS/FAIL since Week 3 Friday)", "",
            f"{rate(len(traj) - len(traj_fail), len(traj))} runs passed." if traj
            else "No trajectory verdicts in these results (recorded from Week 3 Wednesday onward)."]
    for r in traj_fail:
        reasons = "; ".join(f"{c['check']} ({c['reason']})" for c in r["trajectory"]["checks"] if not c["passed"])
        out.append(f"- {r['id']}{' #' + str(r['repeat']) if r.get('repeat') else ''}: {reasons}")
    out += ["", "## LLM judge", ""] + judge_section(judge_file)
    metrics = [r.get("metrics") or {} for r in runs]
    complete = [m for m in metrics if m.get("usage_status") == "complete"]
    seconds = [r["seconds"] for r in runs]
    out += ["", "## Tokens, latency, cost", "",
            f"- Latency: mean {statistics.fmean(seconds):.1f}s, median {statistics.median(seconds):.1f}s, "
            f"max {max(seconds):.1f}s",
            (f"- Tokens (as reported by subAPI, {len(complete)}/{len(runs)} runs): input "
             f"{sum(m['input_tokens'] for m in complete):,}, output {sum(m['output_tokens'] for m in complete):,}; "
             f"mean per run {statistics.fmean(m['input_tokens'] for m in complete):,.0f} in / "
             f"{statistics.fmean(m['output_tokens'] for m in complete):,.0f} out") if complete
            else "- Tokens: not reported",
            f"- Cost: {cost_line(runs)}", ""]
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results", nargs="+", required=True, type=Path)
    parser.add_argument("--judge", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    runs = load_runs(args.results)
    if not runs:
        raise SystemExit("No runs in the given results files")
    out = args.out or REPORTS / f"baseline_{date.today():%Y%m%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_report(runs, [p.name for p in args.results], args.judge))
    print(f"Baseline report written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
