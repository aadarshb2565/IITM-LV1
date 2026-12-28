from __future__ import annotations

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class FreshnessCheck:
    check_type = "freshness"
    source_kind = "metrics"  # freshness breach is treated as an operational signal

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        p = spec.params
        table = str(p.get("table") or "")
        ts_col = str(p.get("timestamp_column") or "")
        max_age = float(p.get("max_age_minutes", 60))
        if "." not in table or not ts_col:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="freshness_breach",
                               weight_value=0.0, query=table, summary="Requires schema.table and timestamp_column"), []
        schema, name = table.split(".", 1)
        data = await ctx.gateway.warehouse_query("table_freshness", {"schema": schema, "table": name, "timestamp_column": ts_col})
        rows = ((data or {}).get("data") or {}).get("rows") or []
        row = rows[0] if rows else {}
        age = row.get("age_minutes")
        age_f = float(age) if age is not None else None
        ev = EvidenceItem(
            evidence_id=evidence_id("fresh", hypothesis_id, table, ts_col),
            source="warehouse",
            kind="freshness",
            query=f"freshness {table}.{ts_col} max_age={max_age}",
            time_range={},
            value=row,
            summary=f"{table} age_minutes={age_f} (max {max_age})",
        )
        if age_f is None:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="freshness_breach",
                               weight_value=0.0, query=ev.query, value=row, summary=ev.summary + " - no timestamp", evidence_ids=[ev.evidence_id]), [ev]
        if age_f > max_age:
            ev.summary += " -> BREACH"
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.SUPPORTS, source_kind=self.source_kind, weight_name="freshness_breach",
                               weight_value=0.45, query=ev.query, value=row, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
        ev.summary += " -> OK"
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=CheckResultStatus.REFUTES, source_kind=self.source_kind, weight_name="weak_refute", weight_value=-0.25,
                           query=ev.query, value=row, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
