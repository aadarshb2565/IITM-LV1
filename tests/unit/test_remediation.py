"""Read-only remediation recommendation and approval package checks."""

import json

import jsonschema
from investigator.engine.remediation import build_remediation
from investigator.engine.topology import TopologyGraph
from investigator.models import (
    ApprovalStatus,
    DiagnosisReport,
    DiagnosisStatus,
    EvidenceItem,
    FixProposal,
    FixProposedChange,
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

    topo = TopologyGraph.from_config(yaml.safe_load(Path("demo/config/topology.yaml").read_text()))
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


def test_reversed_patch_applies_cleanly_and_matches_instructions(tmp_path):
    """A real git diff reversed by build_remediation must restore the pre-commit file."""
    import subprocess
    from pathlib import Path

    import yaml

    repo = tmp_path / "repo"
    (repo / "dbt" / "models" / "staging").mkdir(parents=True)
    target = Path("dbt/models/staging/model.sql")
    good = "select\n  event_ts,\n  updated_at\nfrom raw.orders\n"
    bad = "select\n  event_ts,\n  updated_at,\n  bad_column -- injected defect\nfrom raw.orders\n"
    (repo / target).write_text(good)
    base_blob = subprocess.run(["git", "hash-object", str(repo / target)], cwd=repo,
                               capture_output=True, text=True, check=True).stdout.strip()

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout

    git("init", "-q")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("add", ".")
    git("commit", "-q", "-m", "baseline")
    (repo / target).write_text(bad)
    git("add", ".")
    git("commit", "-q", "-m", "Adjust staging projection")
    bad_blob = subprocess.run(["git", "hash-object", str(repo / target)], cwd=repo,
                              capture_output=True, text=True, check=True).stdout.strip()
    diff_excerpt = git("show", "--format=", "--unified=1", "--stat", "HEAD")

    rep = _report()
    rep.evidence[0].value = {"commits": [{
        "sha": git("rev-parse", "HEAD").strip(),
        "message": "Adjust staging projection",
        "files": [str(target)],
        "diff_excerpt": diff_excerpt,
    }]}
    topo = TopologyGraph.from_config(yaml.safe_load(Path("demo/config/topology.yaml").read_text()))
    rec, pkg = build_remediation(rep, topo)
    assert rec.kind == RemediationKind.PROPOSED_FIX
    assert pkg.status == ApprovalStatus.AWAITING_HUMAN_APPROVAL
    change = rec.proposed_changes[0]
    assert change.diff
    assert change.diff.startswith("diff --git ")
    assert f"index {bad_blob[:7]}..{base_blob[:7]}" in change.diff
    assert "@@ -2,4 +2,3 @@" in change.diff
    assert change.diff.endswith("\n")
    steps = " ".join(change.steps)
    assert "NOT applied" in steps
    assert "bad_column -- injected defect" in steps
    assert "updated_at" in steps
    assert "Remove the added line(s)" not in steps

    work = tmp_path / "post_commit"
    work.mkdir()
    (work / target).parent.mkdir(parents=True)
    (work / target).write_text(bad)
    patch = tmp_path / "reversal.patch"
    patch.write_text(change.diff)
    subprocess.run(["git", "apply", "--check", str(patch)], cwd=work, check=True, capture_output=True, text=True)
    subprocess.run(["git", "apply", str(patch)], cwd=work, check=True, capture_output=True, text=True)
    assert (work / target).read_text() == good


def test_llm_proposal_manual_step_builds_proposed_fix():
    from pathlib import Path

    import yaml

    topo = TopologyGraph.from_config(yaml.safe_load(Path("demo/config/topology.yaml").read_text()))
    proposal = FixProposal(
        summary="Rotate the expired source API credential (human action).",
        proposed_changes=[
            FixProposedChange(
                change_type="manual_step",
                target="source_api credential",
                diff=None,
                summary="Rotate the source_api credential in the credential store.",
                steps=[
                    "Open the credential store and confirm the source_api credential is expired.",
                    "Rotate the source_api credential and store the new value.",
                    "Update the connector configuration to use the new credential.",
                    "Confirm the source-api alert clears and ingestion resumes.",
                ],
                evidence_ids=["ev_demo"],
                protected=True,
                risks=["Credential rotation could briefly disrupt source-api ingestion."],
            )
        ],
        risks=["Requires human action; not automated."],
        impact_if_no_action="Source API ingestion continues to fail.",
        validation_before=["Confirm the new credential value out of band."],
        validation_after=["Confirm source-api alerts clear and ingestion resumes."],
        validation_success=["Source-api task runs succeed."],
        rollback_steps=["Re-check the credential value and connector config if ingestion breaks."],
        rollback_irreversible=["Credentials cannot be un-rotated."],
        confidence_note="No correlated code commit; credential rotation requires manual action.",
    )
    rec, pkg = build_remediation(_report(), topo, llm_proposal=proposal)
    assert rec.kind == RemediationKind.PROPOSED_FIX
    change = rec.proposed_changes[0]
    assert change.change_type == "manual_step"
    assert change.protected is True
    assert change.diff is None
    assert len(change.steps) >= 1
    assert pkg.status == ApprovalStatus.AWAITING_HUMAN_APPROVAL
    assert "No changes have been applied" in pkg.export_note

    schema = json.loads(Path("docs/diagnosis_report.schema.json").read_text())
    report = _report()
    report.remediation, report.approval_package = rec, pkg
    jsonschema.validate(json.loads(report.model_dump_json()), schema)


def test_llm_proposal_invalid_falls_back_to_deterministic():
    from pathlib import Path

    import yaml

    topo = TopologyGraph.from_config(yaml.safe_load(Path("demo/config/topology.yaml").read_text()))
    # Invalid proposal: code_revert with no valid diff and an undeclared target.
    proposal = FixProposal(
        summary="bad fix",
        proposed_changes=[
            FixProposedChange(
                change_type="code_revert",
                target="not_declared.sql",
                diff="not a unified diff",
                summary="x",
                steps=["s"],
                evidence_ids=["ev_demo"],
            )
        ],
    )
    rec, pkg = build_remediation(_report(), topo, llm_proposal=proposal)
    # Invalid proposal -> deterministic revert builder (still a PROPOSED_FIX here because
    # the diagnosis is strong and cited evidence exists).
    assert rec.kind == RemediationKind.PROPOSED_FIX
    assert rec.proposed_changes[0].change_type == "code_revert"
    assert pkg.status == ApprovalStatus.AWAITING_HUMAN_APPROVAL


def test_weak_diagnosis_ignores_llm_proposal():
    from pathlib import Path

    import yaml

    topo = TopologyGraph.from_config(yaml.safe_load(Path("demo/config/topology.yaml").read_text()))
    proposal = FixProposal(
        summary="should not be used",
        proposed_changes=[
            FixProposedChange(
                change_type="manual_step",
                target="dbt_runner",
                diff=None,
                summary="x",
                steps=["s"],
                evidence_ids=["ev_demo"],
            )
        ],
    )
    rec, pkg = build_remediation(_report(inconclusive=True), topo, llm_proposal=proposal)
    assert rec.kind == RemediationKind.FURTHER_INVESTIGATION
    assert rec.proposed_changes[0].diff is None
    assert pkg.status == ApprovalStatus.AWAITING_HUMAN_APPROVAL
