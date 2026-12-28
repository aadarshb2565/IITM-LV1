from __future__ import annotations

import re
from typing import Any

from investigator.engine.fix_validation import FixProposal
from investigator.models import (
    ApprovalPackage,
    ApprovalStatus,
    DiagnosisReport,
    DiagnosisStatus,
    EvidenceItem,
    ImpactAssessment,
    ProposedChange,
    RemediationKind,
    RemediationRecommendation,
    RollbackPlan,
    ValidationPlan,
    Verdict,
)

HUNK_RE = re.compile(r"^@@ -(\d+(?:,\d+)?) \+(\d+(?:,\d+)?) @@(.*)$")
INDEX_RE = re.compile(r"^(index )([0-9a-f]+)\.\.([0-9a-f]+)(.*)$")


def build_remediation(
    report: DiagnosisReport, topology: Any, llm_proposal: FixProposal | None = None
) -> tuple[RemediationRecommendation, ApprovalPackage]:
    """Build a read-only remediation recommendation and approval package.

    This function never applies changes. It summarizes only what is supported by the
    diagnosis and its evidence; anything not observed is marked unknown.

    When `llm_proposal` is provided (and already validated by
    :func:`investigator.engine.fix_validation.validate_fix_proposal`) it is used to
    build the recommendation; otherwise the deterministic revert builder is used.
    """
    top = next((h for h in report.hypotheses if h.hypothesis_id == report.top_hypothesis_id), None)
    cited_ids = _cited_evidence_ids(report, top)
    weak = (
        report.status != DiagnosisStatus.DIAGNOSED
        or top is None
        or top.hypothesis_id == "H_UNKNOWN"
        or report.confidence < 0.45
        or not cited_ids
    )
    if weak:
        rec = _investigation_recommendation(report, top, cited_ids)
    elif llm_proposal is not None:
        rec = _fix_from_llm_proposal(report, top, cited_ids, llm_proposal, topology)
    else:
        rec = _fix_recommendation(report, top, cited_ids, topology)

    pkg = _approval_package(report, rec)
    return rec, pkg


def _cited_evidence_ids(report: DiagnosisReport, top: Any) -> list[str]:
    ids: list[str] = []
    if top is not None:
        ids.extend(top.evidence_ids or [])
    for link in report.causal_chain or []:
        ids.extend(link.evidence_ids or [])
    known = {e.evidence_id for e in report.evidence}
    return _dedupe([eid for eid in ids if eid in known])


def _component_impact(top_component: str | None, topology: Any) -> ImpactAssessment:
    affected_models: list[str] = []
    affected_pipelines: list[str] = []
    unknowns: list[str] = []

    if top_component:
        try:
            downstream = list(topology.downstream(top_component))
        except Exception:
            downstream = []
            unknowns.append("Dependency graph lookup failed; downstream impact is partially unknown.")
        for node in downstream:
            try:
                meta = topology.node_meta(node)
            except Exception:
                meta = {}
            if meta.get("kind") in {"dataset", "table"}:
                affected_models.append(str(meta.get("table") or node))
        try:
            dag_ids = list(topology.setting("orchestration", "dag_ids", []) or [])
        except Exception:
            dag_ids = []
        if dag_ids and any(str(comp) in (top_component or "") for comp in _pipeline_components(topology)):
            affected_pipelines.extend(str(d) for d in dag_ids)
        else:
            unknowns.append("Affected pipeline names are not fully confirmed by available evidence.")
    else:
        unknowns.append("Affected component is unknown.")

    if not affected_models:
        unknowns.append("Affected downstream models are not fully confirmed by available evidence.")
    unknowns.append("Downstream users/consumers are unknown.")

    return ImpactAssessment(
        affected_pipelines=_dedupe(affected_pipelines),
        affected_models=_dedupe(affected_models),
        downstream_users=[],
        impact_if_no_action="Unknown until the affected component and downstream dependencies are confirmed.",
        unknowns=_dedupe(unknowns),
    )


def _pipeline_components(topology: Any) -> list[str]:
    try:
        services = topology.services or {}
    except Exception:
        return []
    return [name for name, meta in services.items() if meta.get("kind") in {"orchestrator", "transformation"}]


def _investigation_recommendation(report: DiagnosisReport, top: Any, cited_ids: list[str]) -> RemediationRecommendation:
    impact = _component_impact(top.component if top else None, NoneSafeTopology())
    false_alarm = report.verdict == Verdict.FALSE_ALARM
    if false_alarm:
        impact.impact_if_no_action = "No persistent fault was observed; the alert may recur if the underlying cause returns."
        summary = "No fix is proposed: the evidence indicates a transient or false alarm. Monitor before taking action."
        steps = [
            "Confirm the alert is no longer firing.",
            "Check whether the symptom recurs before making any change.",
            "No code, configuration, or infrastructure change is proposed.",
        ]
    else:
        impact.impact_if_no_action = (
            "The reported symptom may continue or recur. Business and downstream impact is unknown because the root cause is not confirmed."
        )
        summary = "Evidence is not strong enough for a safe fix. Collect the missing evidence before taking action."
        missing = report.missing_evidence or ["Additional read-only evidence is needed before proposing a fix."]
        steps = [f"Collect read-only evidence: {item}" for item in missing[:6]]
    validation = ValidationPlan(
        before_apply=["Do not apply a fix yet. Confirm the root cause with the missing evidence."],
        after_apply=["Not applicable until a specific fix is proposed and approved."],
        success_criteria=["A single root cause is supported by cited evidence, or the alert is confirmed as a false alarm."],
        unknowns=["Validation steps depend on the confirmed root cause."],
    )
    rollback = RollbackPlan(
        steps=["No fix is proposed, so no rollback is required."],
        irreversible_risks=["None from this recommendation because no change is proposed."],
    )
    return RemediationRecommendation(
        kind=RemediationKind.FURTHER_INVESTIGATION,
        summary=summary,
        proposed_changes=[
            ProposedChange(
                summary=("No fix proposed. Monitor the transient symptom." if false_alarm
                         else "No fix proposed. Perform further read-only investigation."),
                change_type="investigation",
                target=(top.component if top else "unknown"),
                diff=None,
                steps=steps,
                evidence_ids=cited_ids,
            )
        ],
        risks=(
            ["Acting on a transient alert could introduce an unnecessary change."]
            if false_alarm else
            ["Applying a fix without confirmed evidence could make the incident worse or hide the real cause.",
             "The real impact is unknown until the cause is confirmed."]
        ),
        impact=impact,
        validation=validation,
        rollback=rollback,
        supporting_evidence_ids=cited_ids,
        confidence_note=(
            "No fix is proposed because the alert was classified as a false alarm."
            if false_alarm else
            "Further investigation is recommended because diagnosis confidence/evidence is insufficient for a fix."
        ),
    )


def _fix_recommendation(report: DiagnosisReport, top: Any, cited_ids: list[str], topology: Any) -> RemediationRecommendation:
    diff_ev = _find_evidence(report.evidence, kind="code_diff_correlation")
    change_ev = _find_evidence(report.evidence, kind="change_correlation")
    task_ev = _find_evidence(report.evidence, kind="task_run_history")
    log_ev = _find_evidence(report.evidence, kind="log_pattern")
    impact = _component_impact(top.component, topology)
    impact.impact_if_no_action = _impact_if_no_action(top, impact)

    commit = _first_commit(diff_ev) if diff_ev else None
    diff_text = str((commit or {}).get("diff_excerpt") or "").strip() or None
    files = (commit or {}).get("files") or []
    target = files[0] if files else "affected artifact (unknown file)"
    message = str((commit or {}).get("message") or "recent change")
    sha = str((commit or {}).get("sha") or "unknown")
    evidence_ids = _dedupe([
        *cited_ids,
        *([diff_ev.evidence_id] if diff_ev else []),
        *([change_ev.evidence_id] if change_ev else []),
        *([task_ev.evidence_id] if task_ev else []),
        *([log_ev.evidence_id] if log_ev else []),
    ])

    if not diff_text:
        unknowns = [
            "No exact code/config diff was available to generate a specific patch.",
            "The safest exact change is unknown without the missing artifact details.",
        ]
        return RemediationRecommendation(
            kind=RemediationKind.FURTHER_INVESTIGATION,
            summary=f"The likely issue is in {top.component}, but the available evidence is not specific enough to propose an exact safe patch.",
            proposed_changes=[
                ProposedChange(
                    summary="No exact patch proposed. Confirm the specific failing artifact before changing it.",
                    change_type="investigation",
                    target=top.component or "unknown",
                    diff=None,
                    steps=[
                        f"Review the cited evidence for {top.component} and identify the exact failing file or configuration.",
                        "Create an exact patch only after the failing artifact is confirmed from evidence.",
                        "Have a human review and approve the exact patch before any change is made.",
                    ],
                    evidence_ids=evidence_ids,
                )
            ],
            risks=[
                "A guessed patch could fail to fix the issue or create a new failure.",
                "Impact outside the observed component is unknown.",
            ],
            impact=impact,
            validation=ValidationPlan(
                before_apply=["Confirm the exact failing artifact and proposed diff.", "Get human approval before any change."],
                after_apply=["Not applicable until an exact fix is proposed and approved."],
                success_criteria=["An exact, evidence-backed change is identified and reviewed."],
                unknowns=unknowns,
            ),
            rollback=RollbackPlan(
                steps=["No fix is proposed, so no rollback is required."],
                irreversible_risks=["None from this recommendation because no change is proposed."],
            ),
            supporting_evidence_ids=evidence_ids,
            confidence_note="Diagnosis is supported, but the exact safe patch is not fully determined from available evidence.",
        )

    reversed_diff = _reverse_hint(diff_text)
    removed_by_patch = [line[1:].strip() for line in reversed_diff.splitlines()
                        if line.startswith("-") and not line.startswith("---") and line[1:].strip()]
    restored_by_patch = [line[1:].strip() for line in reversed_diff.splitlines()
                         if line.startswith("+") and not line.startswith("+++") and line[1:].strip()]
    if removed_by_patch or restored_by_patch:
        parts = []
        if removed_by_patch:
            parts.append("remove " + "; ".join(f"`{line}`" for line in removed_by_patch[:3]))
        if restored_by_patch:
            parts.append("restore " + "; ".join(f"`{line}`" for line in restored_by_patch[:3]))
        removal_hint = "Apply the reversed patch below: " + " and ".join(parts) + "."
    else:
        removal_hint = "Apply the reversed patch below for the affected file."
    steps = [
        f"Review commit {sha} ({message}) affecting {target}.",
        f"Review the reversed patch for {target} (review required; NOT applied): {removal_hint}",
        "Have a human review and approve the exact patch before any file is changed.",
        "After approval, apply the patch in a development or staging environment first (human action).",
    ]
    risks = [
        "The proposed patch is based on the observed diff; if other unobserved changes exist, reverting only this hunk may be incomplete.",
        "Applying the change without review could affect downstream models that depend on this artifact.",
        "Data correctness after the fix is unknown until validation checks are run.",
    ]
    validation_unknowns: list[str] = []
    if not task_ev:
        validation_unknowns.append("No task-run evidence was attached; rerun impact is unknown.")

    validation = ValidationPlan(
        before_apply=[
            f"Confirm commit {sha} is the intended change and review the exact patch for {target}.",
            "Compile/parse the affected artifact in a non-production environment (human action).",
        ],
        after_apply=[
            "Re-run the affected task or transformation and confirm it succeeds (human action).",
            "Check freshness or row-count checks for affected downstream datasets after the run (human action).",
            "Confirm the related alert clears and no new errors appear in logs (human action).",
        ],
        success_criteria=[
            "The affected task or transformation completes without the previous error.",
            "Affected downstream datasets return to expected freshness and row counts (if measured).",
            "The triggering alert does not re-fire for the same symptom.",
        ],
        unknowns=_dedupe(validation_unknowns + ["Exact pre/post row-count thresholds are unknown."]),
    )
    rollback = RollbackPlan(
        steps=[
            f"Keep the original diff ({sha}) for reference.",
            "If the approved patch causes a new error, restore the previous known-good version in version control (human action).",
            "Re-run the affected task after rollback to confirm system state (human action).",
        ],
        irreversible_risks=[
            "Any downstream data written after an approved fix may need manual correction; whether this applies is unknown.",
        ],
        unknowns=["Whether downstream tables were partially written depends on the materialization behavior and is unknown."],
    )
    return RemediationRecommendation(
        kind=RemediationKind.PROPOSED_FIX,
        summary=f"Propose reverting the recent change in {target} (commit {sha}) after human review.",
        proposed_changes=[
            ProposedChange(
                summary=f"Revert the observed change in {target}.",
                change_type="code_revert",
                target=target,
                diff=reversed_diff,
                steps=steps,
                evidence_ids=evidence_ids,
            )
        ],
        risks=risks,
        impact=impact,
        validation=validation,
        rollback=rollback,
        supporting_evidence_ids=evidence_ids,
        confidence_note="Proposed fix is based on observed code-diff and change evidence; it still requires human review and approval.",
    )


def _fix_from_llm_proposal(
    report: DiagnosisReport,
    top: Any,
    cited_ids: list[str],
    proposal: FixProposal,
    topology: Any,
) -> RemediationRecommendation:
    """Build a recommendation from a validated LLM fix proposal.

    The proposal has already passed :func:`validate_fix_proposal`, so targets,
    evidence citations, diffs and protected-area rules are guaranteed safe.
    """
    change = proposal.proposed_changes[0]
    impact = _component_impact(top.component, topology)
    impact.impact_if_no_action = proposal.impact_if_no_action or _impact_if_no_action(top, impact)

    evidence_ids = _dedupe([*cited_ids, *(change.evidence_ids or [])])

    pc = ProposedChange(
        summary=change.summary or proposal.summary,
        change_type=change.change_type,
        target=change.target or "unknown",
        diff=change.diff,
        steps=list(change.steps),
        evidence_ids=evidence_ids,
        protected=bool(change.protected),
    )

    validation = ValidationPlan(
        before_apply=list(proposal.validation_before) or [
            "Have a human review the exact proposed change before anything is applied.",
        ],
        after_apply=list(proposal.validation_after) or [
            "Confirm the symptom clears and no new errors appear after the change.",
        ],
        success_criteria=list(proposal.validation_success) or [
            "The affected task or transformation completes without the previous error.",
        ],
        unknowns=["Validation details were not fully specified in the proposal."],
    )
    rollback = RollbackPlan(
        steps=list(proposal.rollback_steps) or [
            "Restore the previous known-good version from version control (human action).",
            "Re-run the affected task after rollback to confirm system state (human action).",
        ],
        irreversible_risks=list(proposal.rollback_irreversible) or [
            "Downstream data written after an approved fix may need manual correction.",
        ],
    )
    risks = list(proposal.risks) or [
        "The proposed fix is based on LLM output and must be reviewed by a human before any change.",
    ]

    return RemediationRecommendation(
        kind=RemediationKind.PROPOSED_FIX,
        summary=proposal.summary or "Propose a fix after human review.",
        proposed_changes=[pc],
        risks=risks,
        impact=impact,
        validation=validation,
        rollback=rollback,
        supporting_evidence_ids=evidence_ids,
        confidence_note=proposal.confidence_note or "Proposed fix is based on LLM output; human review required.",
    )


def _impact_if_no_action(top: Any, impact: ImpactAssessment) -> str:
    parts = []
    if top and top.component:
        parts.append(f"The issue in {top.component} is likely to continue.")
    if impact.affected_models:
        parts.append(f"Affected downstream datasets may remain stale or incorrect: {', '.join(impact.affected_models[:5])}.")
    else:
        parts.append("Downstream dataset impact is unknown.")
    if impact.affected_pipelines:
        parts.append(f"Affected pipeline runs may continue to fail or produce delayed data: {', '.join(impact.affected_pipelines[:3])}.")
    parts.append("Downstream user impact is unknown.")
    return " ".join(parts)


def _approval_package(report: DiagnosisReport, rec: RemediationRecommendation) -> ApprovalPackage:
    impact_summary = rec.impact.impact_if_no_action
    impact_summary += f" Downstream users: {', '.join(rec.impact.downstream_users[:5]) or 'unknown'}."

    unknowns = _dedupe([
        *(rec.impact.unknowns or []),
        *(rec.validation.unknowns or []),
        *(rec.rollback.unknowns or []),
    ])
    top = next((h for h in report.hypotheses if h.hypothesis_id == report.top_hypothesis_id), None)
    diagnosis_summary = report.symptom_summary or report.title
    if top and top.hypothesis_id != "H_UNKNOWN":
        diagnosis_summary = f"Likely cause: {top.mechanism} (component: {top.component})."

    return ApprovalPackage(
        status=ApprovalStatus.AWAITING_HUMAN_APPROVAL,
        action_requested=(
            "Review and approve the proposed fix before any change is made."
            if rec.kind == RemediationKind.PROPOSED_FIX
            else "Review and acknowledge the no-action recommendation."
            if report.verdict == Verdict.FALSE_ALARM
            else "Review and approve the next investigation steps before taking action."
        ),
        recommendation_kind=rec.kind,
        diagnosis_summary=diagnosis_summary,
        proposed_fix_summary=rec.summary,
        risks=rec.risks,
        impact_summary=impact_summary,
        validation_summary="; ".join(rec.validation.before_apply[:2] + rec.validation.after_apply[:2]) or "Unknown.",
        rollback_summary="; ".join(rec.rollback.steps[:2]) or "Unknown.",
        evidence_ids=rec.supporting_evidence_ids,
        unknowns=unknowns,
        export_note="This package is for human review only. No changes have been applied.",
    )


def _find_evidence(evidence: list[EvidenceItem], *, kind: str) -> EvidenceItem | None:
    return next((e for e in evidence if e.kind == kind), None)


def _first_commit(ev: EvidenceItem | None) -> dict | None:
    value = ev.value if ev and isinstance(ev.value, dict) else {}
    commits = value.get("commits") or []
    if commits and isinstance(commits[0], dict):
        return commits[0]
    return None


def _reverse_hint(diff_text: str) -> str:
    """Return a valid reversed unified diff that `git apply` can consume.

    `git show --stat` output is trimmed to the unified diff; `index` hashes and
    hunk line counts are swapped, and `+`/`-` lines are flipped. File headers stay
    `--- a/<path>` / `+++ b/<path>` because the reversed patch turns the observed
    post-commit file back into the pre-commit file.
    """
    lines = diff_text.splitlines()
    start = next((i for i, line in enumerate(lines)
                  if line.startswith("diff --git ") or line.startswith("--- ")), None)
    if start is None:
        return "# No applicable unified diff found in code evidence."
    out: list[str] = []
    for line in lines[start:]:
        idx = INDEX_RE.match(line)
        if idx:
            out.append(f"{idx.group(1)}{idx.group(3)}..{idx.group(2)}{idx.group(4)}")
            continue
        hunk = HUNK_RE.match(line)
        if hunk:
            out.append(f"@@ -{hunk.group(2)} +{hunk.group(1)} @@{hunk.group(3)}")
            continue
        if line.startswith("+") and not line.startswith("+++"):
            out.append("-" + line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            out.append("+" + line[1:])
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        s = str(item).strip()
        if s and s not in out:
            out.append(s)
    return out


class NoneSafeTopology:
    def downstream(self, _component: str) -> list[str]:
        return []

    def node_meta(self, _node: str) -> dict[str, Any]:
        return {"kind": "unknown"}

    def setting(self, _section: str, _key: str, default: Any = None) -> Any:
        return default
