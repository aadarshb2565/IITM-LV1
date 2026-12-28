"""Strict validation of LLM fix proposals before they enter a report.

Every LLM-proposed fix is validated here. On any problem the caller falls
back to the deterministic revert builder; nothing invalid ever reaches a
report.
"""

from __future__ import annotations

import re
from typing import Any

from investigator.models import DiagnosisReport, FixProposal

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")
DIFF_GIT_RE = re.compile(r"^diff --git ")

_PROTECTED_KEYWORDS = (
    "credential", "credentials", "secret", "secrets", "password", "passwd",
    "api_key", "apikey", "private_key", "privatekey", "access_token",
    "accesstoken", "client_secret", "clientsecret", "gateway allowlist",
    "allowlist", "alert silence", "monitoring mutation",
)


def _looks_like_protected(target: str, diff: str | None, protected_areas: set[str]) -> bool:
    text = " ".join([target or "", diff or ""]).lower()
    for area in protected_areas:
        if area and area.lower() in text:
            return True
    for kw in _PROTECTED_KEYWORDS:
        if kw in text:
            return True
    return False


def _valid_unified_diff(diff: str | None) -> bool:
    if not diff or not diff.strip():
        return False
    lines = diff.splitlines()
    has_hunk = any(HUNK_RE.match(line) for line in lines)
    has_git = any(DIFF_GIT_RE.match(line) for line in lines)
    return bool(has_hunk or has_git)


def validate_fix_proposal(
    proposal: FixProposal,
    *,
    report_evidence_ids: set[str],
    declared_targets: set[str],
    protected_areas: set[str],
) -> list[str]:
    """Validate an LLM fix proposal.

    Returns a list of human-readable problems. An empty list means the
    proposal is valid and safe to use.
    """
    problems: list[str] = []

    if not proposal.proposed_changes:
        problems.append("No proposed changes in the fix proposal.")
        return problems

    # The schema calls for at most one primary change; only consider the first.
    change = proposal.proposed_changes[0]

    ctype = change.change_type
    target = (change.target or "").strip()
    diff = change.diff
    evidence_ids = [str(e) for e in (change.evidence_ids or [])]

    # Every cited evidence id must exist in the collected report evidence.
    uncited = [eid for eid in evidence_ids if eid not in report_evidence_ids]
    if uncited:
        problems.append(f"Uncited evidence ids: {', '.join(uncited)}")

    # manual_step must carry no diff and is explicitly non-automatable.
    if ctype == "manual_step":
        if diff:
            problems.append("manual_step changes must not carry a diff.")
        if not change.steps:
            problems.append("manual_step changes must include numbered human steps.")
        change.protected = True
    elif ctype in {"code_revert", "config_change"}:
        # Diff required and must be a valid unified diff.
        if not _valid_unified_diff(diff):
            problems.append(f"{ctype} requires a valid unified diff.")
        # Target must resolve to a declared topology/architecture path/service/dataset.
        if target and target not in declared_targets:
            problems.append(f"Target '{target}' is not declared in topology/architecture.")
        # Diffs may never touch protected areas.
        if _looks_like_protected(target, diff, protected_areas):
            problems.append(f"Target '{target}' touches a protected area; diffs are not allowed there.")
            change.protected = True
    elif ctype == "investigation":
        if diff:
            problems.append("investigation changes must not carry a diff.")
    else:
        problems.append(f"Unknown change_type '{ctype}'.")

    return problems


def protected_areas_from_architecture(architecture_text: str) -> set[str]:
    """Parse the '## Protected areas' section of an architecture description."""
    areas: set[str] = set()
    capturing = False
    for line in architecture_text.splitlines():
        stripped = line.strip()
        if stripped == "## Protected areas":
            capturing = True
            continue
        if stripped.startswith("## ") and stripped != "## Protected areas":
            capturing = False
            continue
        if capturing and stripped.startswith("-"):
            body = stripped[1:].strip()
            # take the leading noun phrase / first sentence fragment
            for kw in _PROTECTED_KEYWORDS:
                if kw in body.lower():
                    areas.add(kw)
            areas.add(body.split(":")[0].split(" and ")[0].strip()[:60])
    return areas


def declared_targets_from_topology(topology: Any) -> set[str]:
    """Collect every service/dataset name and code repository path declared in topology."""
    targets: set[str] = set()
    try:
        for name in (topology.services or {}).keys():
            targets.add(str(name))
    except Exception:
        pass
    try:
        for name in (topology.datasets or {}).keys():
            targets.add(str(name))
    except Exception:
        pass
    try:
        path = topology.code_repository.path
    except Exception:
        path = None
    if path:
        targets.add(path)
    return targets


def cited_evidence_ids(report: DiagnosisReport) -> set[str]:
    """Evidence ids cited by the top hypothesis and causal chain, restricted to collected evidence."""
    known = {e.evidence_id for e in (report.evidence or [])}
    cited: set[str] = set()
    top = next((h for h in (report.hypotheses or []) if h.hypothesis_id == report.top_hypothesis_id), None)
    if top:
        cited.update(str(e) for e in (top.evidence_ids or []))
    for link in report.causal_chain or []:
        cited.update(str(e) for e in (link.evidence_ids or []))
    return cited & known
