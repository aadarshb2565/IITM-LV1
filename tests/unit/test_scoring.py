from investigator.engine.scoring import score_hypotheses
from investigator.models import CheckResult, CheckResultStatus, FailureDomain, Hypothesis


def _cfg():
    return {
        "unknown": {"fixed_score": 0.0},
        "weights": {
            "log_error_pattern": 0.35,
            "metric_baseline_deviation": 0.45,
            "weak_refute": -0.25,
            "refuting_evidence": -0.60,
        },
        "thresholds": {
            "min_score_for_diagnosis": 0.55,
            "min_margin_over_unknown": 0.10,
            "min_independent_sources_for_confident": 2,
            "max_confidence_when_single_source": 0.5,
            "inconclusive_below_confidence": 0.45,
        },
    }


def test_inconclusive_when_no_support():
    h = Hypothesis(hypothesis_id="H1", component="x", failure_domain=FailureDomain.OTHER, mechanism="m")
    ranked, expl = score_hypotheses([h], {"H1": []}, _cfg())
    assert expl["inconclusive"] is True
    assert ranked[0].hypothesis_id == "H_UNKNOWN"


def test_supporting_evidence_beats_unknown():
    h = Hypothesis(hypothesis_id="H1", component="x", failure_domain=FailureDomain.OTHER, mechanism="m")
    results = {
        "H1": [
            CheckResult(check_id="c1", hypothesis_id="H1", check_type="log_pattern", status=CheckResultStatus.SUPPORTS,
                        source_kind="logs", weight_name="log_error_pattern", weight_value=0.35, query="q", summary="s"),
            CheckResult(check_id="c2", hypothesis_id="H1", check_type="metric_baseline", status=CheckResultStatus.SUPPORTS,
                        source_kind="metrics", weight_name="metric_baseline_deviation", weight_value=0.45, query="q2", summary="s2"),
        ]
    }
    ranked, expl = score_hypotheses([h], results, _cfg())
    assert ranked[0].hypothesis_id == "H1"
    assert expl["inconclusive"] is False
    assert ranked[0].confidence > 0.45


def test_single_source_is_capped():
    h = Hypothesis(hypothesis_id="H1", component="x", failure_domain=FailureDomain.OTHER, mechanism="m")
    results = {
        "H1": [
            CheckResult(check_id="c1", hypothesis_id="H1", check_type="log_pattern", status=CheckResultStatus.SUPPORTS,
                        source_kind="logs", weight_name="log_error_pattern", weight_value=0.35, query="q", summary="s"),
        ]
    }
    ranked, expl = score_hypotheses([h], results, _cfg())
    top = next(x for x in ranked if x.hypothesis_id == "H1")
    assert top.confidence <= 0.51  # capped then renormalized
    assert expl["inconclusive"] is True  # below threshold/margin logic may also apply
