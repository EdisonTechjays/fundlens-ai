"""Week 3 Friday: raised provider retry defaults (Week 2 review gap) and trajectory counting.

HTTP is mocked; no live provider or model calls.
"""

import dataclasses
from unittest.mock import patch

import requests

from config import Settings
from services.retry import RETRYABLE_STATUS, RetryPolicy, get_with_retries
from tests.conftest import fake_http_response
from tests.test_retry_policy import FakeClock
from tests.test_stock_tools import av_body
from tools.mutual_fund_tools import MutualFundTools
from tools.stock_tools import AV_RETRYABLE_STATUS, StockTools

HTTP = "requests.get"  # services.retry and both tools share the requests module
SECRET = "FRI-SECRET-KEY"


def stock(settings):
    return StockTools(dataclasses.replace(settings, alpha_vantage_api_key=SECRET))


# ---------- defaults ----------

def test_retry_defaults_are_raised():
    fields = {f.name: f.default for f in dataclasses.fields(Settings)}
    assert fields["mfapi_max_retries"] == 2
    assert fields["alpha_vantage_max_retries"] == 1


def test_alpha_vantage_never_retries_429_but_mfapi_does():
    assert 429 in RETRYABLE_STATUS and 429 not in AV_RETRYABLE_STATUS
    assert AV_RETRYABLE_STATUS == {500, 502, 503, 504}


# ---------- MFapi: 2 retries ----------

def test_mfapi_recovers_on_third_attempt(settings):
    replies = [requests.ConnectionError("reset"), fake_http_response(status_code=503),
               fake_http_response(json_data=[{"schemeCode": 102000, "schemeName": "HDFC Large Cap Fund"}])]
    with patch(HTTP, side_effect=replies) as get:
        result = MutualFundTools(settings).search_mutual_funds("HDFC")
    assert result["ok"] is True and get.call_count == 3


def test_mfapi_does_not_retry_404(settings):
    with patch(HTTP, return_value=fake_http_response(status_code=404)) as get:
        MutualFundTools(settings).search_mutual_funds("HDFC")
    assert get.call_count == 1


# ---------- Alpha Vantage: 1 retry, transient only ----------

def test_alpha_vantage_retries_5xx_once_then_succeeds(settings):
    with patch(HTTP, side_effect=[fake_http_response(status_code=503),
                                  fake_http_response(json_data=av_body())]) as get:
        result = stock(settings).get_stock_history("RELIANCE.BSE", "1m")
    assert result["ok"] is True and get.call_count == 2


def test_alpha_vantage_retries_connection_error_once(settings):
    with patch(HTTP, side_effect=requests.ConnectionError(f"apikey={SECRET}")) as get:
        result = stock(settings).get_stock_history("RELIANCE.BSE", "1m")
    assert result["error"]["type"] == "connection_error" and get.call_count == 2
    assert SECRET not in str(result)


def test_alpha_vantage_429_is_not_retried(settings):
    with patch(HTTP, return_value=fake_http_response(status_code=429)) as get:
        result = stock(settings).get_stock_history("RELIANCE.BSE", "1m")
    assert result["error"]["type"] == "rate_limited" and get.call_count == 1


def test_alpha_vantage_quota_body_is_not_retried(settings):
    for key in ("Note", "Information"):
        body = {key: f"Rate limit reached for key {SECRET}."}
        with patch(HTTP, return_value=fake_http_response(json_data=body)) as get:
            result = stock(settings).get_stock_history("RELIANCE.BSE", "1m")
        assert result["error"]["type"] == "rate_limited" and get.call_count == 1
        assert SECRET not in str(result)


# ---------- the 30 s retry budget still bounds slow timeouts ----------

def _slow_timeouts(clock, seconds):
    def raise_timeout(*args, **kwargs):
        clock.now += seconds
        raise requests.Timeout()
    return raise_timeout


def _run(policy, timeout):
    clock = FakeClock()
    with patch("services.retry.requests.get", side_effect=_slow_timeouts(clock, timeout)) as get:
        outcome = get_with_retries("https://p.test/x", params=None, timeout=timeout, policy=policy,
                                   provider="Test", sleep=clock.sleep, clock=clock, rand=lambda: 1.0)
    return outcome, get.call_count


def test_full_mfapi_timeouts_get_one_retry_within_budget():
    # 10 s timeout, 1 s/2 s backoff, 30 s budget: 10+1+10=21 OK; 21+2+10=33 > 30, so the 3rd attempt is skipped.
    outcome, calls = _run(RetryPolicy(max_retries=2, base_delay=1, jitter=False, budget_seconds=30), 10)
    assert calls == 2 and outcome.attempts[-1]["decision"] == "give_up_budget"


def test_full_alpha_vantage_timeout_is_not_retried_within_budget():
    # 15 s timeout, 2 s backoff: 15+2+15=32 > 30, so a full timeout is never retried (saves quota).
    outcome, calls = _run(RetryPolicy(max_retries=1, base_delay=2, jitter=False, budget_seconds=30,
                                      retryable_status=AV_RETRYABLE_STATUS), 15)
    assert calls == 1 and outcome.attempts[-1]["decision"] == "give_up_budget"


# ---------- trajectory checks count toward PASS/FAIL ----------

from evals.trajectory import apply_trajectory  # noqa: E402

FAILED_TRAJ = {"passed": False, "checks": [{"check": "no_repeated_call", "passed": False, "reason": "repeated"},
                                           {"check": "max_tool_calls:4", "passed": True, "reason": "ok"}]}


def test_failed_trajectory_turns_pass_into_fail_with_reason():
    r = apply_trajectory({"outcome": "PASS", "failure_reasons": [], "trajectory": FAILED_TRAJ})
    assert r["outcome"] == "FAIL" and r["code_outcome"] == "PASS"
    assert r["failure_reasons"] == ["trajectory no_repeated_call: repeated"]


def test_trajectory_does_not_touch_provider_errors_passes_or_cases_without_expectations():
    assert apply_trajectory({"outcome": "PROVIDER_ERROR", "trajectory": FAILED_TRAJ})["outcome"] == "PROVIDER_ERROR"
    assert apply_trajectory({"outcome": "PASS", "trajectory": {"passed": True, "checks": []}})["outcome"] == "PASS"
    assert apply_trajectory({"outcome": "PASS", "trajectory": None})["outcome"] == "PASS"
    assert apply_trajectory({"outcome": "FAIL", "failure_reasons": ["x"], "trajectory": FAILED_TRAJ})[
        "failure_reasons"] == ["x"]


def test_apply_trajectory_is_idempotent():
    r = apply_trajectory({"outcome": "PASS", "failure_reasons": [], "trajectory": FAILED_TRAJ})
    assert apply_trajectory(r)["failure_reasons"] == ["trajectory no_repeated_call: repeated"]


# ---------- judge rubric v2: the judge sees provider attempts ----------

def test_judge_evidence_shows_retry_attempts_only_when_retried():
    from evals.judge import evidence_summary
    failed = {"name": "search_mutual_funds", "arguments": {"query": "HDFC"},
              "result": {"ok": False, "error": {"type": "connection_error", "message": "Could not connect"}},
              "attempts": [{"outcome": "connection_error"}, {"outcome": "connection_error"}]}
    single = {"name": "get_mutual_fund_nav", "arguments": {"scheme_code": 1}, "result": {"ok": True, "data": {}},
              "attempts": [{"outcome": "http_200"}]}
    text = evidence_summary({"tool_calls": [failed, single]})
    assert "[provider attempts: 2 (1 retry): connection_error, connection_error]" in text
    assert text.count("provider attempts") == 1


def test_rubric_is_v2():
    from evals.judge import load_rubric
    version, text = load_rubric()
    assert version == "v2" and "even when the answer explains why" in text and "provider attempts" in text
