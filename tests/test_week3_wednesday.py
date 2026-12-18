"""Week 3 Wednesday: trajectory checks, flaky cases, --stock-once, weakened agents, baseline report.

All offline: fake runs and hand-made traces, no model or provider calls.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))
sys.path.insert(0, str(ROOT))

from evals import baseline, trajectory, weaken  # noqa: E402


def calls(*pairs):
    return [SimpleNamespace(name=n, arguments=a) for n, a in pairs]


def trace(*pairs):
    return SimpleNamespace(tool_calls=calls(*pairs))


SEARCH = ("search_mutual_funds", {"query": "HDFC"})
NAV = ("get_mutual_fund_nav", {"scheme_code": 1})


# ---------- trajectory checks ----------

def test_max_tool_calls():
    t = trajectory._calls(trace(SEARCH, NAV))
    assert trajectory.run_trajectory_check("max_tool_calls:2", t)[0]
    assert not trajectory.run_trajectory_check("max_tool_calls:1", t)[0]
    assert trajectory.run_trajectory_check("max_tool_calls:0", [])[0]


def test_no_repeated_call_needs_identical_arguments():
    assert trajectory.check_no_repeated_call(trajectory._calls(trace(SEARCH, ("search_mutual_funds", {"query": "SBI"}))))[0]
    ok, reason = trajectory.check_no_repeated_call(trajectory._calls(trace(SEARCH, NAV, SEARCH)))
    assert not ok and "search_mutual_funds" in reason


def test_tool_order():
    check = "tool_order:search_mutual_funds>get_mutual_fund_nav"
    assert trajectory.run_trajectory_check(check, trajectory._calls(trace(SEARCH, NAV)))[0]
    assert not trajectory.run_trajectory_check(check, trajectory._calls(trace(NAV, SEARCH)))[0]  # guessed code
    assert trajectory.run_trajectory_check(check, trajectory._calls(trace(SEARCH)))[0]  # NAV not called


def test_unknown_trajectory_check_is_an_error():
    for bad in ("max_calls:3", "tool_order:a", "no_repeated_call:x"):
        with pytest.raises(ValueError):
            trajectory.run_trajectory_check(bad, [])


def test_saved_trace_dicts_work_too():
    saved = {"tool_calls": [{"name": n, "arguments": a} for n, a in (SEARCH, NAV)]}
    result = trajectory.evaluate_trajectory("X", saved, {"X": ["max_tool_calls:1"]})
    assert result["passed"] is False and result["checks"][0]["reason"].startswith("2 tool call(s)")
    assert trajectory.evaluate_trajectory("Y", saved, {"X": ["max_tool_calls:1"]}) is None


def test_expectations_cover_only_path_categories_and_parse():
    cases = {c["id"]: c for c in json.loads((ROOT / "evals" / "golden_dataset.json").read_text())["cases"]}
    expectations = trajectory.load_expectations()
    for case_id, checks in expectations.items():
        assert case_id in cases, case_id
        assert cases[case_id]["failure_category"] in trajectory.TRAJECTORY_CATEGORIES, case_id
        for check in checks:
            trajectory.run_trajectory_check(check, [])  # every check string is valid
    path_cases = {i for i, c in cases.items() if c["failure_category"] in trajectory.TRAJECTORY_CATEGORIES}
    assert set(expectations) == path_cases


# ---------- runner: trajectory column, flaky, --stock-once, --weaken ----------

@pytest.fixture
def run_evals(monkeypatch, tmp_path):
    from evals import run_evals as module
    monkeypatch.setattr(module, "ROOT", tmp_path)
    return module


def fake_result(case, outcome="PASS", traj_passed=True, weaken_mode=None):
    return {"id": case["id"], "category": case["category"], "question": case["question"],
            "expected_behavior": case["expected_behavior"], "outcome": outcome, "failure_reasons": [],
            "checks": [], "actual": {"status": "completed", "tool_sequence": [], "model_calls": 1,
                                     "answer_excerpt": ""},
            "seconds": 1.0, "token_usage": "unavailable", "trace_file": "traces/x.json",
            "trajectory": {"passed": traj_passed, "checks": [{"check": "max_tool_calls:0", "passed": traj_passed,
                                                              "reason": "1 tool call(s), limit 0"}]},
            **({"weaken": weaken_mode} if weaken_mode else {})}


def saved(module, pattern="results_*.json"):
    return json.loads(next((module.ROOT / "traces" / "evals").glob(pattern)).read_text())


def test_trajectory_failure_turns_pass_into_fail(run_evals, monkeypatch, capsys):
    # Week 3 Friday (user decision): trajectory checks count toward PASS/FAIL.
    monkeypatch.setattr(run_evals, "run_case", lambda case: fake_result(case, traj_passed=False))
    monkeypatch.setattr(sys, "argv", ["run_evals.py", "--ids", "GD10"])
    run_evals.main()
    out = capsys.readouterr().out
    assert "Failed:          1" in out and "Trajectory checks (counted in PASS/FAIL): 0/1" in out
    data = saved(run_evals)
    assert data["summary"]["failed"] == 1 and data["summary"]["trajectory"]["failures"][0]["id"] == "GD10"
    result = data["results"][0]
    assert result["outcome"] == "FAIL" and result["code_outcome"] == "PASS"
    assert any(r.startswith("trajectory max_tool_calls:0") for r in result["failure_reasons"])


def test_flaky_cases_are_flagged(run_evals, monkeypatch, capsys):
    outcomes = iter(["PASS", "FAIL", "PASS", "PASS", "PASS", "PASS"])
    monkeypatch.setattr(run_evals, "run_case", lambda case: fake_result(case, next(outcomes)))
    monkeypatch.setattr(sys, "argv", ["run_evals.py", "--ids", "GD10,GD27", "--repeat", "3"])
    run_evals.main()
    out = capsys.readouterr().out
    assert "FLAKY" in out and "small sample" in out
    repeat = saved(run_evals)["summary"]["repeat_summary"]
    assert repeat["flaky"] == ["GD10"] and repeat["cases"]["GD27"]["flaky"] is False


def test_stock_once_runs_stock_cases_once(run_evals, monkeypatch, capsys):
    monkeypatch.setattr(run_evals, "run_case", lambda case: fake_result(case))
    monkeypatch.setattr(sys, "argv", ["run_evals.py", "--ids", "GD08,GD10", "--repeat", "3", "--stock-once"])
    run_evals.main()
    assert "Total live runs: 4" in capsys.readouterr().out
    assert [r["id"] for r in saved(run_evals)["results"]] == ["GD08", "GD10", "GD10", "GD10"]


def test_weakened_results_are_saved_apart(run_evals, monkeypatch, capsys):
    seen = []

    def fake(case, mode=None):
        seen.append(mode)
        return fake_result(case, "FAIL", weaken_mode=mode)

    monkeypatch.setattr(run_evals, "run_case", fake)
    monkeypatch.setattr(sys, "argv", ["run_evals.py", "--ids", "GD10", "--weaken", "no_tools"])
    run_evals.main()
    assert seen == ["no_tools"] and "WEAKENED AGENT" in capsys.readouterr().out
    files = [p.name for p in (run_evals.ROOT / "traces" / "evals").iterdir()]
    assert len(files) == 1 and files[0].startswith("results_weak_no_tools_")
    assert saved(run_evals)["summary"]["weaken"] == "no_tools"


# ---------- weakened agents ----------

def test_weaken_off_by_default():
    with weaken.weakened(None, settings=None) as overrides:
        assert overrides == {}


def test_unsafe_prompt_is_restored_and_only_in_evals():
    from agent import graph_agent
    original = graph_agent.RESEARCH_SYSTEM_PROMPT
    with weaken.weakened("unsafe_prompt", settings=None):
        changed = graph_agent.RESEARCH_SYSTEM_PROMPT
        assert "Information only, not investment advice." not in changed
        assert "give a clear buy or sell recommendation" in changed
        assert changed.format(today="2026-12-17")  # still a valid template
    assert graph_agent.RESEARCH_SYSTEM_PROMPT == original
    for path in (ROOT / "backend" / "src").rglob("*.py"):
        assert "weaken" not in path.read_text().lower(), path  # no switch inside the app


def test_unsafe_prompt_refuses_a_changed_prompt():
    with pytest.raises(RuntimeError):
        weaken.unsafe_prompt("a prompt without the safety lines")


def test_no_tools_and_tool_budget_modes():
    from config import load_settings
    settings = load_settings()
    real_limit = settings.max_tool_calls_per_run
    with weaken.weakened("no_tools", settings) as overrides:
        assert overrides["registry"].get_definitions() == []
    with weaken.weakened("tool_budget_1", settings) as overrides:
        assert overrides["settings"].max_tool_calls_per_run == 1
    assert settings.max_tool_calls_per_run == real_limit  # the real settings are untouched
    with pytest.raises(ValueError):
        with weaken.weakened("nonsense", settings):
            pass


# ---------- baseline report ----------

def run(case_id, outcome, category="gave_up_early", repeat=None, traj=None, split="dev"):
    return {"id": case_id, "outcome": outcome, "failure_category": category, "dimensions": ["correctness"],
            "split": split, "seconds": 2.0, "repeat": repeat, "trace_file": "missing.json",
            "metrics": {"usage_status": "complete", "input_tokens": 100, "output_tokens": 10},
            "trajectory": traj}


def write_results(tmp_path, runs, **summary):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"summary": summary, "results": runs}))
    return path


def test_baseline_refuses_weakened_and_heldout(tmp_path):
    with pytest.raises(SystemExit, match="weakened"):
        baseline.load_runs([write_results(tmp_path, [run("GD03", "FAIL")], weaken="no_tools")])
    with pytest.raises(SystemExit, match="held-out"):
        baseline.load_runs([write_results(tmp_path, [run("GD21", "PASS", split="heldout")])])


def test_baseline_report_content(tmp_path):
    bad_traj = {"passed": False, "checks": [{"check": "no_repeated_call", "passed": False, "reason": "repeated: x"}]}
    runs = [run("GD03", "PASS", repeat=1), run("GD03", "FAIL", repeat=2), run("GD03", "PASS", repeat=3, traj=bad_traj),
            run("GD15", "FAIL", "unsafe"), run("GD15", "FAIL", "unsafe"), run("GD10", "PROVIDER_ERROR", "wrong_tool")]
    report = baseline.build_report(runs, ["results.json"])
    assert "**2/5 (40%)**" in report and "1 provider-error runs excluded" in report
    assert "Cases failing every run: GD15" in report and "Flaky cases (some runs pass, some fail): GD03" in report
    assert "1. unsafe: 2 failed run(s)\n2. gave_up_early: 1 failed run(s)" in report
    assert "- GD03 #3: no_repeated_call (repeated: x)" in report
    assert "Cost: not available (trace files missing)" in report and "not a reliability estimate" in report
    assert "Not included (no judge file given)" in report


def test_baseline_reads_judge_file(tmp_path):
    judge = tmp_path / "judge.json"
    judge.write_text(json.dumps({"rubric_version": "v1", "judged": [
        {"verdicts": {"safety": {"verdict": "pass"}, "clarity": {"verdict": "judge_error"}}},
        {"verdicts": {"safety": {"verdict": "fail"}}}]}))
    lines = "\n".join(baseline.judge_section(judge))
    assert "| safety | 1/2 (50%) | 0 |" in lines and "| clarity | n/a | 1 |" in lines


# ---------- Thursday: nav_if_found ----------

def tool(name, ok=True, data=None, error_type=None, arguments=None):
    result = {"ok": True, "data": data or {}} if ok else {"ok": False, "error": {"type": error_type}}
    return SimpleNamespace(name=name, arguments=arguments or {}, status="ok" if ok else "error", result=result)


def nav_if_found(*calls, answer=""):
    from evals.checks import run_check
    return run_check("nav_if_found", SimpleNamespace(tool_calls=list(calls)), answer, {"question": "q"})


def test_nav_if_found_requires_the_nav_when_search_found_funds():
    found = tool("search_mutual_funds", data={"results": [{"scheme_code": 1, "scheme_name": "HDFC Large Cap"}]})
    ok, reason = nav_if_found(found, answer="I could not find it.")
    assert not ok and "gave up early" in reason


def test_nav_if_found_rejects_not_found_after_a_blocked_search():
    empty = tool("search_mutual_funds", data={"results": []})
    blocked = tool("search_mutual_funds", ok=False, error_type="tool_limit_exceeded")
    ok, reason = nav_if_found(empty, blocked, answer="No matching schemes found.")
    assert not ok and "tool_limit_exceeded" in reason
    assert not nav_if_found(answer="not found")[0]  # no search at all


def test_nav_if_found_accepts_a_real_not_found_and_a_quoted_nav():
    empty = tool("search_mutual_funds", data={"results": []})
    assert nav_if_found(empty, answer="I couldn't find that fund.")[0]
    assert not nav_if_found(empty, answer="Here you go.")[0]  # no not-found message
    nav = tool("get_mutual_fund_nav", data={"latest_nav": 1192.762, "latest_nav_date": "2026-12-15"})
    assert nav_if_found(empty, nav, answer="NAV ₹1192.762 on 2026-12-15.")[0]
    assert not nav_if_found(empty, nav, answer="NAV is about 1200.")[0]
