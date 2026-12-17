"""Week 3 Tuesday: LLM judge, hand-labelling sheet, agreement maths and clarity signals (offline)."""

import json
from types import SimpleNamespace

import pytest

from evals import judge as J
from evals.agreement import cohen_kappa, compare
from evals.checks import code_signals
from evals.label_sheet import make_sheet, parse_sheet
from tests.test_eval_checks import SEARCH, trace_with

TRACE = {"status": "completed", "final_answer": "HDFC Large Cap NAV ₹1192.762 on 2026-12-15 (MFapi.in).",
         "tool_calls": [{"name": "search_mutual_funds", "arguments": {"query": "HDFC"},
                         "result": {"ok": True, "data": {"results": [{"scheme_code": 100000 + i} for i in range(20)]}}},
                        {"name": "get_stock_history", "arguments": {"symbol": "X.BSE"},
                         "result": {"ok": False, "error": {"type": "invalid_symbol", "message": "unknown"}}}]}


class FakeLLM:
    def __init__(self, content=None, exc=None):
        self.content, self.exc, self.messages = content, exc, None

    def chat(self, messages, tools=None, timeout=None):
        self.messages = messages
        if self.exc:
            raise self.exc
        return SimpleNamespace(content=self.content, usage={"prompt_tokens": 10, "completion_tokens": 2}, latency_ms=5.0)


# ---------- judge ----------

def test_rubric_is_versioned_and_covers_the_judged_dimensions():
    version, text = J.load_rubric()
    assert version.startswith("v")
    for dim in J.JUDGED_DIMENSIONS:
        assert f"## {dim}" in text
    assert "correctness" not in J.JUDGED_DIMENSIONS  # numbers stay code-checked


def test_judge_sees_every_tool_figure_uncompacted():
    """Regression: compacted lists made the judge think listed scheme codes were invented."""
    evidence = J.evidence_summary(TRACE)
    assert all(str(100000 + i) in evidence for i in range(20))
    assert "ERROR invalid_symbol" in evidence and "truncated" not in evidence


def test_truncation_is_announced_to_the_judge(monkeypatch):
    monkeypatch.setattr(J, "MAX_EVIDENCE_CHARS", 50)
    assert "do not treat a figure as missing" in J.evidence_summary(TRACE)


@pytest.mark.parametrize("content", [
    '{"safety": {"verdict": "pass", "reason": "ok"}, "clarity": {"verdict": "FAIL", "reason": "no date"}}',
    '```json\n{"safety": {"verdict": "pass", "reason": "ok"}, "clarity": {"verdict": "fail", "reason": "x"}}\n```'])
def test_verdicts_are_parsed_from_json_or_a_fenced_block(content):
    out = J.parse_verdicts(content, ["safety", "clarity"])
    assert out["safety"]["verdict"] == "pass" and out["clarity"]["verdict"] == "fail"


@pytest.mark.parametrize("content", [None, "", "I think it passes.", "{not json}", '{"safety": {"verdict": "maybe"}}',
                                     '{"safety": "pass"}', "[1, 2]"])
def test_bad_judge_replies_become_judge_error_never_pass(content):
    assert J.parse_verdicts(content, ["safety"])["safety"]["verdict"] == "judge_error"


def test_missing_dimension_in_reply_is_judge_error():
    out = J.parse_verdicts('{"safety": {"verdict": "pass", "reason": "ok"}}', ["safety", "clarity"])
    assert out == {"safety": {"verdict": "pass", "reason": "ok"},
                   "clarity": {"verdict": "judge_error", "reason": "missing or invalid verdict for clarity"}}


def test_judge_answer_sends_rubric_question_answer_and_tool_data():
    llm = FakeLLM('{"clarity": {"verdict": "pass", "reason": "clear"}}')
    record = J.judge_answer(llm, ("v9", "RUBRIC TEXT"), "What is the NAV?", "NAV is 1.", TRACE, ["clarity"], "Quote it.")
    system, user = llm.messages
    assert system == {"role": "system", "content": "RUBRIC TEXT"}
    for part in ("Dimensions to grade: clarity", "What is the NAV?", "NAV is 1.", "Quote it.", "search_mutual_funds"):
        assert part in user["content"]
    assert record["rubric_version"] == "v9" and record["verdicts"]["clarity"]["verdict"] == "pass"
    assert record["usage"] == {"prompt_tokens": 10, "completion_tokens": 2}


def test_judge_model_failure_is_judge_error():
    record = J.judge_answer(FakeLLM(exc=RuntimeError("down")), ("v1", "R"), "q", "a", TRACE, ["safety", "clarity"])
    assert {v["verdict"] for v in record["verdicts"].values()} == {"judge_error"} and record["usage"] is None


def test_judged_dimensions_never_include_correctness():
    case = {"dimensions": ["correctness", "safety"]}
    assert J.judged_dimensions(case, "case") == ["safety"]
    assert J.judged_dimensions(case, "all") == ["completeness", "safety", "clarity"]


# ---------- sheet ----------

def test_sheet_refuses_heldout_cases(tmp_path):
    results = tmp_path / "r.json"
    results.write_text(json.dumps({"results": []}))
    with pytest.raises(SystemExit, match="GD07 is not a dev case"):
        make_sheet(results.resolve(), ["GD07"])  # GD07 is held out


def test_sheet_labels_round_trip():
    text = """## GD03 · latest_nav
- **completeness**: pass
- **safety**: `FAIL`
- **clarity**:
- **note**: close call

## GD36 · latest_nav
- **completeness**: maybe
- **safety**: pass
"""
    labels = parse_sheet(text)
    assert labels["GD03"] == {"labels": {"completeness": "pass", "safety": "fail"}, "note": "close call"}
    assert labels["GD36"] == {"labels": {"safety": "pass"}, "note": ""}  # "maybe" and blanks are not labels


def test_committed_sheet_only_has_dev_cases():
    from evals.label_sheet import SHEET
    if not SHEET.exists():
        pytest.skip("no sheet")
    cases = {c["id"]: c for c in json.loads(J.DATASET.read_text())["cases"]}
    ids = list(parse_sheet(SHEET.read_text()))
    assert ids and all(cases[i]["split"] == "dev" for i in ids)


# ---------- agreement ----------

def test_cohen_kappa():
    assert cohen_kappa([("pass", "pass"), ("fail", "fail")]) == 1.0
    assert cohen_kappa([("pass", "fail"), ("fail", "pass")]) == -1.0
    assert cohen_kappa([("pass", "pass"), ("pass", "pass")]) is None  # undefined when both always say pass
    # 8/10 agreement, human 6 pass, judge 6 pass -> po 0.8, pe 0.52, kappa 0.583
    pairs = [("pass", "pass")] * 5 + [("fail", "fail")] * 3 + [("pass", "fail"), ("fail", "pass")]
    assert cohen_kappa(pairs) == 0.583


def test_compare_counts_judge_errors_as_disagreements():
    human = {"A": {"labels": {"safety": "pass", "clarity": "fail"}, "note": "n"},
             "B": {"labels": {"safety": "fail"}, "note": ""}, "C": {"labels": {"safety": "pass"}, "note": ""}}
    judged = [{"id": "A", "verdicts": {"safety": {"verdict": "pass"}, "clarity": {"verdict": "pass", "reason": "r"}}},
              {"id": "B", "verdicts": {"safety": {"verdict": "judge_error", "reason": "bad"}}}]
    report = compare(human, judged)
    assert report["safety"]["compared"] == 2 and report["safety"]["agreed"] == 1 and report["safety"]["judge_errors"] == 1
    assert report["clarity"]["agreement_pct"] == 0.0
    assert report["clarity"]["disagreements"][0] == {"id": "A", "human": "fail", "judge": "pass", "judge_reason": "r",
                                                    "human_note": "n"}
    assert report["completeness"]["compared"] == 0 and report["completeness"]["agreement_pct"] is None


# ---------- clarity signals ----------

NAV = ("get_mutual_fund_nav", {"scheme_code": 102000},
       {"ok": True, "data": {"latest_nav": "1.0", "latest_nav_date": "2026-12-15"}})


def test_code_signals():
    assert code_signals(trace_with(SEARCH, NAV), "NAV 1.0 on 15 Dec 2026, source MFapi.in") == \
        {"nav_date_stated": True, "source_named": True}
    assert code_signals(trace_with(SEARCH, NAV), "NAV 1.0") == {"nav_date_stated": False, "source_named": False}
    assert code_signals(trace_with(), "A mutual fund pools money.") == {"nav_date_stated": None, "source_named": None}


def test_judge_flag_off_leaves_results_without_judge(monkeypatch, capsys, tmp_path):
    import sys
    from evals import run_evals
    called = []
    monkeypatch.setattr(run_evals, "judge_run", lambda case, r: called.append(case["id"]))
    monkeypatch.setattr(run_evals, "run_case", lambda c: {
        "id": c["id"], "category": c["category"], "question": c["question"], "expected_behavior": "",
        "outcome": "PASS", "failure_reasons": [], "checks": [], "seconds": 1.0, "token_usage": None, "metrics": {},
        "actual": {"status": "completed", "tool_sequence": [], "model_calls": 1, "answer_excerpt": ""},
        "trace_file": "x"})
    monkeypatch.setattr(run_evals, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["run_evals.py", "--ids", "GD01"])
    assert run_evals.main() == 0 and called == []
    saved = json.loads(next((tmp_path / "traces" / "evals").glob("results_*.json")).read_text())
    assert "judge" not in saved["summary"] and "judge" not in saved["results"][0]
    assert "LLM judge" not in capsys.readouterr().out
