"""Read-only Level 2 recommendation and approval package checks."""

import json

import jsonschema
from investigator.engine.remediation import build_remediation
from investigator.engine.topology import TopologyGraph
from investigator.models import (
    ApprovalStatus,
    DiagnosisReport,
    DiagnosisStatus,
    EvidenceItem,
    Hypothesis,
    RemediationKind,
    Severity,
    Verdict,
)


def _report(*, inconclusive: bool = False) -> DiagnosisReport:
    evid = EvidenceItem(
        evidence_id="ev_demo",
        source="code_repository",
        kind="code_diff_correlation",
        query="code-diff since=x",
        summary="Found 1 code commit.",
        value={"commits": [{"sha": "abc123", "message": "change", "files": ["model.sql"],
                            "diff_excerpt": "--- a/model.sql\n+++ b/model.sql\n@@ -1 +1 @@\n-old\n+bad\n"}]},
    )
    top = Hypothesis(
        hypothesis_id="H_UNKNOWN" if inconclusive else "H1",
        component="unknown" if inconclusive else "dbt_runner",
        failure_domain="other" if inconclusive else "sql_or_transformation_error",
        mechanism="Unknown." if inconclusive else "A transformation error.",
        evidence_ids=[] if inconclusive else ["ev_demo"],
    )
    return DiagnosisReport(
        incident_id="inc_1",
        status=DiagnosisStatus.INCONCLUSIVE if inconclusive else DiagnosisStatus.DIAGNOSED,
        verdict=Verdict.UNCERTAIN if inconclusive else Verdict.REAL,
        severity=Severity.MEDIUM,
        title="Incident",
        symptom_summary="alert=PipelineTaskFailed",
        hypotheses=[top],
        top_hypothesis_id=top.hypothesis_id,
        confidence=0.2 if inconclusive else 0.6,
        evidence=[evid],
        missing_evidence=["No usable metrics evidence collected."],
    )


def test_proposed_fix_and_approval_gate():
    from pathlib import Path

    import yaml

    topo = TopologyGraph.from_config(yaml.safe_load(Path("config/topology.yaml").read_text()))
    rec, pkg = build_remediation(_report(), topo)
    assert rec.kind == RemediationKind.PROPOSED_FIX
    assert rec.proposed_changes[0].diff and "-bad" in rec.proposed_changes[0].diff
    assert rec.supporting_evidence_ids == ["ev_demo"]
    assert rec.risks and rec.impact.impact_if_no_action and rec.validation.before_apply
    assert "staging.stg_orders" in rec.impact.affected_models
    assert "marts.mart_orders_daily" in rec.impact.affected_models
    assert "daily_pipeline" in rec.impact.affected_pipelines
    assert rec.impact.downstream_users == []
    assert rec.validation.after_apply and rec.validation.success_criteria and rec.rollback.steps
    assert pkg.status == ApprovalStatus.AWAITING_HUMAN_APPROVAL
    assert "No changes have been applied" in pkg.export_note
    assert "unknown" in " ".join(pkg.unknowns).lower()

    schema = json.loads(Path("docs/diagnosis_report.schema.json").read_text())
    report = _report()
    report.remediation, report.approval_package = rec, pkg
    jsonschema.validate(json.loads(report.model_dump_json()), schema)


def test_inconclusive_recommends_investigation():
    rec, pkg = build_remediation(_report(inconclusive=True), None)
    assert rec.kind == RemediationKind.FURTHER_INVESTIGATION
    assert rec.proposed_changes[0].diff is None
    assert "No fix proposed" in rec.proposed_changes[0].summary
    assert pkg.status == ApprovalStatus.AWAITING_HUMAN_APPROVAL


def test_false_alarm_proposes_no_change():
    rep = _report()
    rep.top_hypothesis_id = None
    rep.verdict = Verdict.FALSE_ALARM
    rec, pkg = build_remediation(rep, None)
    assert rec.kind == RemediationKind.FURTHER_INVESTIGATION
    assert rec.proposed_changes[0].diff is None
    assert "No fix is proposed" in rec.summary
    assert "No code" in " ".join(rec.proposed_changes[0].steps)
    assert pkg.status == ApprovalStatus.AWAITING_HUMAN_APPROVAL
