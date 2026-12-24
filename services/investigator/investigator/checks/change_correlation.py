from __future__ import annotations

from datetime import datetime, timedelta, timezone

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class ChangeCorrelationCheck:
    check_type = "change_correlation"
    source_kind = "changes"

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        params = spec.params
        window = int(params.get("window_minutes", 60))
        component = params.get("component")
        start, end, effective = ctx.time_window(window)
        data = await ctx.gateway.change_log(since=start, until=end, component=component, limit=100)
        raw_items = ((data or {}).get("data") or {}).get("items") or []
        # Baseline-maintenance/reset markers are operational bookkeeping, not causal changes.
        items = [c for c in raw_items if isinstance(c, dict)
                 and str(c.get("change_type", "")).lower() != "reset"
                 and str(c.get("component", "")).lower() != "platform"]
        ev = EvidenceItem(
            evidence_id=evidence_id("change", hypothesis_id, str(component), start, end),
            source="change_log",
            kind="change_correlation",
            query=f"changes component={component} since={start}",
            time_range={"start": start, "end": end, "window_minutes": effective},
            value={"count": len(items), "items": items[:10]},
            summary=f"Found {len(items)} recent changes for component={component or 'any'} in last {effective}m.",
        )
        if items:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.SUPPORTS, source_kind=self.source_kind, weight_name="change_correlation",
                               weight_value=0.5, query=ev.query, time_range=ev.time_range, value=ev.value, summary=ev.summary,
                               evidence_ids=[ev.evidence_id]), [ev]
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=CheckResultStatus.REFUTES, source_kind=self.source_kind, weight_name="weak_refute", weight_value=-0.25,
                           query=ev.query, time_range=ev.time_range, value=ev.value,
                           summary=ev.summary + " No correlated recent change found.", evidence_ids=[ev.evidence_id]), [ev]


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
