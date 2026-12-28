"""Validation of LLM fix proposals: malformed/invalid proposals fall back."""

from __future__ import annotations

from investigator.engine.fix_validation import validate_fix_proposal
from investigator.models import (
    DiagnosisReport,
    DiagnosisStatus,
    EvidenceItem,
    FixProposal,
    FixProposedChange,
    Hypothesis,
    Severity,
    Verdict,
)


def _report(*, with_evidence: bool = True) -> DiagnosisReport:
    evid = EvidenceItem(
        evidence_id="ev_corr",
        source="code_repository",
        kind="code_diff_correlation",
        query="code-diff since=x",
        summary="Found 1 correlated commit.",
        value={"commits": [{"sha": "abc123", "files": ["stg_orders.sql"], "diff_excerpt": "diff --git a/stg_orders.sql b/stg_orders.sql\n@@ -1 +1 @@\n-old\n+new\n"}]},
    )
    top = Hypothesis(
        hypothesis_id="H1",
        component="dbt_runner",
        failure_domain="sql_or_transformation_error",
        mechanism="A transformation error.",
        causal_chain=["dbt_runner", "bad SQL", "observed symptom"],
        evidence_ids=["ev_corr"],
    )
    return DiagnosisReport(
        incident_id="inc_1",
        status=DiagnosisStatus.DIAGNOSED,
        verdict=Verdict.REAL,
        severity=Severity.MEDIUM,
        title="Incident",
        symptom_summary="alert=PipelineTaskFailed",
        hypotheses=[top],
        top_hypothesis_id="H1",
        confidence=0.6,
        evidence=[evid] if with_evidence else [],
    )


def _proposal(**overrides) -> FixProposal:
    change = FixProposedChange(
        change_type="code_revert",
        target="stg_orders.sql",
        diff="diff --git a/stg_orders.sql b/stg_orders.sql\n@@ -1 +1 @@\n-new\n+old\n",
        summary="Revert the correlated change.",
        steps=["Review the patch.", "Have a human approve."],
        evidence_ids=["ev_corr"],
        risks=["Revert may be incomplete."],
    )
    for k, v in overrides.items():
        setattr(change, k, v)
    return FixProposal(
        summary="Proposed fix.",
        proposed_changes=[change],
        risks=["Review required."],
        impact_if_no_action="The symptom continues.",
        validation_before=["Review the patch."],
        validation_after=["Confirm symptom clears."],
        validation_success=["Task completes."],
        rollback_steps=["Restore previous version."],
        rollback_irreversible=["Downstream data may need correction."],
        confidence_note="Well supported by code-diff evidence.",
    )


def test_valid_proposal_passes():
    props = validate_fix_proposal(
        _proposal(),
        report_evidence_ids={"ev_corr"},
        declared_targets={"dbt_runner", "stg_orders.sql", "/opt/pipeline_repo"},
        protected_areas={"credential", "secret"},
    )
    assert props == []


def test_malformed_proposal_falls_back():
    props = validate_fix_proposal(
        _proposal(change_type="investigation", diff="not-a-diff", target="nowhere.sql", evidence_ids=["ev_missing"]),
        report_evidence_ids={"ev_corr"},
        declared_targets={"dbt_runner", "stg_orders.sql"},
        protected_areas=set(),
    )
    assert props
    joined = "; ".join(props)
    assert "uncited" in joined or "Uncited" in joined
    assert "investigation changes must not carry a diff" in joined


def test_unknown_target_rejected():
    props = validate_fix_proposal(
        _proposal(target="totally_unknown_path.sql"),
        report_evidence_ids={"ev_corr"},
        declared_targets={"dbt_runner", "stg_orders.sql"},
        protected_areas=set(),
    )
    assert any("not declared" in p for p in props)


def test_protected_area_patch_rejected():
    props = validate_fix_proposal(
        _proposal(target="credentials.yml", diff="diff --git a/credentials.yml b/credentials.yml\n@@ -1 +1 @@\n-old_secret\n+new_secret\n"),
        report_evidence_ids={"ev_corr"},
        declared_targets={"dbt_runner", "stg_orders.sql", "credentials.yml"},
        protected_areas={"credential", "secret"},
    )
    assert any("protected area" in p for p in props)


def test_manual_step_carrying_diff_rejected():
    props = validate_fix_proposal(
        _proposal(change_type="manual_step", diff="diff --git a/x b/x\n@@ -1 +1 @@\n-old\n+new\n", evidence_ids=[]),
        report_evidence_ids={"ev_corr"},
        declared_targets={"dbt_runner"},
        protected_areas=set(),
    )
    assert any("manual_step" in p and "diff" in p for p in props)


def test_uncited_evidence_rejected():
    props = validate_fix_proposal(
        _proposal(evidence_ids=["ev_corr", "ev_never_collected"]),
        report_evidence_ids={"ev_corr"},
        declared_targets={"dbt_runner", "stg_orders.sql"},
        protected_areas=set(),
    )
    assert any("ev_never_collected" in p for p in props)


def test_manual_step_without_steps_rejected():
    props = validate_fix_proposal(
        _proposal(change_type="manual_step", diff=None, steps=[], evidence_ids=[]),
        report_evidence_ids=set(),
        declared_targets={"dbt_runner"},
        protected_areas=set(),
    )
    assert any("manual_step changes must include numbered human steps" in p for p in props)


def test_no_proposed_changes_rejected():
    props = validate_fix_proposal(
        FixProposal(summary="x", proposed_changes=[]),
        report_evidence_ids=set(),
        declared_targets=set(),
        protected_areas=set(),
    )
    assert any("No proposed changes" in p for p in props)
