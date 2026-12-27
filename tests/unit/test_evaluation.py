"""Unit tests for evaluation harness outcome classification and non-filtering wait."""
from __future__ import annotations

import time

from evaluation import run as eval_run


def test_wait_for_new_report_returns_wrong_prediction_without_timeout(monkeypatch):
    now = time.time()
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    wrong_report = {
        "incident_id": "inc_wrong",
        "generated_at": ts,
        "symptom_summary": "alert=PipelineTaskFailed",
        "status": "INCONCLUSIVE",
        "verdict": "UNCERTAIN",
        "confidence": 0.25,
    }
    monkeypatch.setattr(eval_run, "list_incidents", lambda: [{"incident_id": "inc_wrong"}])
    monkeypatch.setattr(eval_run, "get_report", lambda _iid: wrong_report)

    report, latency = eval_run.wait_for_new_report(now - 5, alert="PipelineTaskFailed", timeout_s=5, poll_s=0.01)
    assert report is not None
    assert report["incident_id"] == "inc_wrong"
    assert report["verdict"] == "UNCERTAIN"
    assert latency < 2.0


def test_score_report_separates_ok_wrong_error_and_timeout():
    expected = {"verdict": "REAL", "domains": ["sql_or_transformation_error"], "component": "dbt_runner"}

    ok = eval_run.score_report(
        {
            "incident_id": "1",
            "status": "DIAGNOSED",
            "verdict": "REAL",
            "confidence": 0.6,
            "top_hypothesis_id": "H1",
            "hypotheses": [{"hypothesis_id": "H1", "component": "dbt_runner", "failure_domain": "sql_or_transformation_error"}],
        },
        expected,
    )
    assert ok["outcome"] == "ok"
    assert ok["error"] is None

    wrong = eval_run.score_report(
        {
            "incident_id": "2",
            "status": "INCONCLUSIVE",
            "verdict": "UNCERTAIN",
            "confidence": 0.2,
            "top_hypothesis_id": "H_UNKNOWN",
            "hypotheses": [{"hypothesis_id": "H_UNKNOWN", "component": "unknown", "failure_domain": "other"}],
        },
        expected,
    )
    assert wrong["outcome"] == "wrong_prediction"
    assert "verdict" in (wrong["error"] or "")

    err = eval_run.score_report({"incident_id": "3", "status": "FAILED", "verdict": "UNCERTAIN", "error": "boom"}, expected)
    assert err["outcome"] == "error"
    assert "boom" in (err["error"] or "")

    timeout = eval_run.score_report(None, expected, timeout_s=120)
    assert timeout["outcome"] == "timeout"
    assert timeout["status"] == "timeout"
    assert "120s" in (timeout["error"] or "")

    agg = eval_run.aggregate([ok, wrong, err, timeout])
    assert agg["wrong_predictions"] == 1
    assert agg["errors"] == 1
    assert agg["timeouts"] == 1
