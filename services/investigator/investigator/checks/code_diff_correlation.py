from __future__ import annotations

from datetime import datetime, timedelta, timezone

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem
from investigator.redaction import redact_text


class CodeDiffCorrelationCheck:
    """Correlates incident window with commits in the pipeline code repository."""

    check_type = "code_diff_correlation"
    source_kind = "changes"

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        window = int(spec.params.get("window_minutes", 120))
        start, end, effective = ctx.time_window(window)
        data = await ctx.gateway.code_diff(since=start, limit=10)
        commits = (((data or {}).get("data") or {}).get("commits") or [])[:10]
        compact = [
            {
                "sha": c.get("sha"),
                "timestamp": c.get("timestamp"),
                "message": redact_text(str(c.get("message") or ""))[:300],
                "files": (c.get("files") or [])[:20],
                "diff_excerpt": redact_text(str(c.get("diff_excerpt") or ""))[:1200],
            }
            for c in commits
        ]
        ev = EvidenceItem(
            evidence_id=evidence_id("codediff", hypothesis_id, start, str([c.get("sha") for c in compact])),
            source="code_repository",
            kind="code_diff_correlation",
            query=f"code-diff since={start}",
            time_range={"start": start, "end": end, "window_minutes": effective},
            value={"commit_count": len(compact), "commits": compact},
            summary=f"Found {len(compact)} code commits in the last {effective}m.",
        )
        if compact:
            return make_result(
                check_id=evidence_id("chk", hypothesis_id, self.check_type, str(spec.params)),
                hypothesis_id=hypothesis_id,
                check_type=self.check_type,
                status=CheckResultStatus.SUPPORTS,
                source_kind=self.source_kind,
                weight_name="code_diff_correlation",
                weight_value=0.35,
                query=ev.query,
                time_range=ev.time_range,
                value=ev.value,
                summary=ev.summary + " Latest: " + compact[0]["message"][:120],
                evidence_ids=[ev.evidence_id],
            ), [ev]
        return make_result(
            check_id=evidence_id("chk", hypothesis_id, self.check_type, str(spec.params)),
            hypothesis_id=hypothesis_id,
            check_type=self.check_type,
            status=CheckResultStatus.REFUTES,
            source_kind=self.source_kind,
            weight_name="weak_refute",
            weight_value=-0.25,
            query=ev.query,
            time_range=ev.time_range,
            value=ev.value,
            summary=ev.summary + " No correlated code commit found.",
            evidence_ids=[ev.evidence_id],
        ), [ev]
