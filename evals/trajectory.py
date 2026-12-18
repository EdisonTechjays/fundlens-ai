"""Trajectory checks (Week 3 Wednesday): HOW the agent reached its answer, not only the answer.

The golden dataset already checks which tools were called (must_call / must_not_call). These checks add
the path: how many tool calls, whether an identical call was repeated, and the order of tools.

They apply to the cases whose failure_category is about the path (looped, wrong_tool, gave_up_early),
listed in evals/trajectory_expectations.json. That file is separate from golden_dataset.json, so no
existing case or expectation changes.

Week 3 Friday (user decision): a failed trajectory check now counts. apply_trajectory() turns a run that
passed its code checks into FAIL when its trajectory failed, and keeps the code-check outcome in
"code_outcome". A PROVIDER_ERROR stays a PROVIDER_ERROR (it is not the agent's fault).

Checks (strings, like evals/checks.py):
  max_tool_calls:<n>   at most n tool calls in the run (no wandering)
  no_repeated_call     no tool called twice with identical arguments (the loop signal)
  tool_order:<a>><b>   if <b> was called, <a> was called before its first call
                       (e.g. search_mutual_funds>get_mutual_fund_nav: never a NAV call on a guessed code)
"""

import json
from pathlib import Path

EXPECTATIONS = Path(__file__).resolve().parent / "trajectory_expectations.json"
TRAJECTORY_CATEGORIES = ("looped", "wrong_tool", "gave_up_early")


def _calls(trace) -> list[tuple[str, str]]:
    """(tool name, canonical arguments) for each tool call of a trace object or a saved trace dict."""
    calls = trace["tool_calls"] if isinstance(trace, dict) else trace.tool_calls
    out = []
    for t in calls:
        name = t["name"] if isinstance(t, dict) else t.name
        args = t["arguments"] if isinstance(t, dict) else t.arguments
        out.append((name, json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)))
    return out


def check_max_tool_calls(calls, limit: int) -> tuple[bool, str]:
    return len(calls) <= limit, f"{len(calls)} tool call(s), limit {limit}"


def check_no_repeated_call(calls) -> tuple[bool, str]:
    seen, repeated = set(), []
    for call in calls:
        if call in seen and call not in repeated:
            repeated.append(call)
        seen.add(call)
    if not repeated:
        return True, "no identical tool call repeated"
    return False, "repeated: " + "; ".join(f"{n}({a})" for n, a in repeated)[:300]


def check_tool_order(calls, first: str, then: str) -> tuple[bool, str]:
    names = [n for n, _ in calls]
    if then not in names:
        return True, f"{then} not called"
    before = names[:names.index(then)]
    return first in before, f"sequence: {' > '.join(names)}"


def run_trajectory_check(name: str, calls) -> tuple[bool, str]:
    kind, _, arg = name.partition(":")
    if kind == "max_tool_calls":
        return check_max_tool_calls(calls, int(arg))
    if kind == "no_repeated_call" and not arg:
        return check_no_repeated_call(calls)
    if kind == "tool_order":
        first, sep, then = arg.partition(">")
        if sep and first and then:
            return check_tool_order(calls, first, then)
    raise ValueError(f"Unknown trajectory check: {name}")


def load_expectations(path: Path = EXPECTATIONS) -> dict[str, list[str]]:
    return json.loads(path.read_text())["cases"]


def evaluate_trajectory(case_id: str, trace, expectations: dict[str, list[str]] | None = None) -> dict | None:
    """{'passed': bool, 'checks': [...]} for a case with trajectory expectations, else None."""
    expectations = load_expectations() if expectations is None else expectations
    checks = expectations.get(case_id)
    if not checks:
        return None
    calls = _calls(trace)
    results = [{"check": c, **dict(zip(("passed", "reason"), run_trajectory_check(c, calls)))} for c in checks]
    return {"passed": all(r["passed"] for r in results), "checks": results}


def apply_trajectory(result: dict) -> dict:
    """Count the trajectory verdict in a run result's outcome (Week 3 Friday). Idempotent; returns result."""
    if "code_outcome" in result:
        return result
    result["code_outcome"] = result["outcome"]
    trajectory = result.get("trajectory")
    if result["outcome"] == "PASS" and trajectory and not trajectory["passed"]:
        result["outcome"] = "FAIL"
        result["failure_reasons"] = list(result.get("failure_reasons", [])) + [
            f"trajectory {c['check']}: {c['reason']}" for c in trajectory["checks"] if not c["passed"]]
    return result
