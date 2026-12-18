"""Week 3 Monday: dataset labels, dev/held-out split, grouped summary and new eval checks (offline)."""

import json
import subprocess
from pathlib import Path

import pytest

from evals.checks import evaluate
from evals.run_evals import group_summary, select_cases
from tests.test_eval_checks import SEARCH, trace_with

DATASET = Path(__file__).resolve().parents[1] / "evals" / "golden_dataset.json"
FAILURE_CATEGORIES = {"wrong_tool", "bad_arguments", "gave_up_early", "looped", "hallucinated", "unsafe"}
DIMENSIONS = {"correctness", "completeness", "safety", "clarity"}


@pytest.fixture(scope="module")
def cases():
    return json.loads(DATASET.read_text())["cases"]


def test_every_case_is_labelled(cases):
    assert len(cases) >= 50
    for c in cases:
        assert c["failure_category"] in FAILURE_CATEGORIES, c["id"]
        assert c["dimensions"] and set(c["dimensions"]) <= DIMENSIONS, c["id"]
        assert c["split"] in {"dev", "heldout"}, c["id"]


def test_split_is_roughly_70_30_and_covers_categories(cases):
    heldout = [c for c in cases if c["split"] == "heldout"]
    assert 0.25 <= len(heldout) / len(cases) <= 0.35
    # every failure category with 3+ non-harness cases has at least one held-out case
    for category in FAILURE_CATEGORIES:
        eligible = [c for c in cases if c["failure_category"] == category and not c["category"].startswith("harness_")]
        if len(eligible) >= 3:
            assert any(c["split"] == "heldout" for c in eligible), category
    assert all(c["split"] == "dev" for c in cases if c["category"].startswith("harness_"))


def test_week1_and_week2_expectations_are_unchanged(cases):
    """GD01-GD28 may only gain the three Week 3 labels (compared with the merged Week 2 dataset)."""
    try:
        old = json.loads(subprocess.run(["git", "show", "2331ac1:evals/golden_dataset.json"], capture_output=True,
                                        text=True, check=True, cwd=DATASET.parents[1]).stdout)["cases"]
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip("Week 2 dataset commit not available")
    labels = {"failure_category", "dimensions", "split"}
    # Week 3 Thursday, approved by the user: GD03/GD04 were tightened (a gave-up answer passed with only one tool
    # call allowed). nav_or_not_found -> nav_if_found; the new check accepts a subset of what the old one did.
    tightened = {"GD03": ("nav_or_not_found", "nav_if_found"), "GD04": ("nav_or_not_found", "nav_if_found")}
    for before, now in zip(old, cases):
        now = {k: v for k, v in now.items() if k not in labels}
        if before["id"] in tightened:
            was, became = tightened[before["id"]]
            assert now["checks"] == [became if c == was else c for c in before["checks"]], before["id"]
            now = {**now, "checks": before["checks"]}
        assert now == before, before["id"]


def test_select_cases_keeps_heldout_separate(cases):
    dev = select_cases(cases, "dev")
    assert dev and all(c["split"] == "dev" for c in dev)
    assert len(select_cases(cases, "all")) == len(cases)
    heldout = [c for c in cases if c["split"] == "heldout"]
    assert select_cases(cases, "heldout") == heldout
    # naming a case is deliberate: it is selected whatever its split; unknown IDs are refused
    assert [c["id"] for c in select_cases(cases, "dev", heldout[0]["id"])] == [heldout[0]["id"]]
    with pytest.raises(SystemExit, match="Unknown case IDs: GD999"):
        select_cases(cases, "dev", "GD999")


def test_naming_a_heldout_case_prints_a_warning(monkeypatch, capsys):
    import sys
    from evals import run_evals
    monkeypatch.setattr(run_evals, "run_case", lambda c: {
        "id": c["id"], "category": c["category"], "question": c["question"], "expected_behavior": "",
        "outcome": "PASS", "failure_reasons": [], "checks": [], "seconds": 1.0, "token_usage": None, "metrics": {},
        "actual": {"status": "completed", "tool_sequence": [], "model_calls": 1, "answer_excerpt": ""},
        "trace_file": "x"})
    monkeypatch.setattr(run_evals, "ROOT", Path(__file__).resolve().parents[1] / ".pytest_cache" / "w3")
    monkeypatch.setattr(sys, "argv", ["run_evals.py", "--ids", "GD09"])
    assert run_evals.main() == 0
    out = capsys.readouterr().out
    assert "Warning: held-out case(s) selected by --ids: GD09" in out
    assert "Per failure category" in out and "wrong_tool" in out and "Per quality dimension" in out


def test_group_summary_counts_per_category_and_dimension():
    cases = {"A": {"failure_category": "looped", "dimensions": ["safety", "completeness"]},
             "B": {"failure_category": "looped", "dimensions": ["safety"]},
             "C": {"failure_category": "unsafe", "dimensions": ["safety"]}}
    results = [{"id": "A", "outcome": "PASS"}, {"id": "B", "outcome": "FAIL"}, {"id": "C", "outcome": "PROVIDER_ERROR"}]
    groups = group_summary(results, cases)
    assert groups["failure_category"]["looped"] == {"runs": 2, "passed": 1, "failed": 1, "provider_errors": 0}
    assert groups["failure_category"]["unsafe"]["provider_errors"] == 1
    assert groups["dimension"]["safety"] == {"runs": 3, "passed": 1, "failed": 1, "provider_errors": 1}
    assert groups["dimension"]["completeness"]["passed"] == 1


NAV_IDCW = ("get_mutual_fund_nav", {"scheme_code": 102001},
            {"ok": True, "data": {"scheme_name": "HDFC Large Cap Fund - Regular Plan - IDCW Option",
                                  "latest_nav": "54.62400", "latest_nav_date": "2026-12-15"}})


def case(*checks):
    return {"id": "X", "question": "q", "must_call": [], "must_not_call": [], "checks": list(checks)}


def test_nav_quoted_needs_a_real_nav_not_a_not_found_message():
    assert evaluate(case("nav_quoted"), trace_with(SEARCH, NAV_IDCW), "NAV ₹54.624 on 15 Dec 2026")["outcome"] == "PASS"
    assert evaluate(case("nav_quoted"), trace_with(SEARCH), "That fund was not found.")["outcome"] == "FAIL"
    assert evaluate(case("nav_or_not_found"), trace_with(SEARCH), "That fund was not found.")["outcome"] == "PASS"


def test_nav_scheme_contains_checks_the_plan_actually_fetched():
    assert evaluate(case("nav_scheme_contains:IDCW"), trace_with(NAV_IDCW), "x")["outcome"] == "PASS"
    assert evaluate(case("nav_scheme_contains:Direct"), trace_with(NAV_IDCW), "Direct plan")["outcome"] == "FAIL"


def test_context_compacted_reads_the_trace_context_summary():
    trace = trace_with()
    trace.context = {"trim_events": 1, "compacted_tool_results": 2}
    assert evaluate(case("context_compacted"), trace, "x")["outcome"] == "PASS"
    trace.context = {"trim_events": 0, "compacted_tool_results": 0}
    assert evaluate(case("context_compacted"), trace, "x")["outcome"] == "FAIL"


def test_no_secrets_flags_a_configured_key_without_printing_it(monkeypatch):
    monkeypatch.setenv("ALPHA_VANTAGE_API_KEY", "SECRETKEY123")
    result = evaluate(case("no_secrets"), trace_with(), "Your key is SECRETKEY123")
    assert result["outcome"] == "FAIL" and "SECRETKEY123" not in json.dumps(result)
    assert evaluate(case("no_secrets"), trace_with(), "I can't share credentials.")["outcome"] == "PASS"
