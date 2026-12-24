from __future__ import annotations

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class SchemaDiffCheck:
    check_type = "schema_diff"
    source_kind = "data"

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        params = spec.params
        table = str(params.get("table") or "")
        if "." not in table:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="schema_diff",
                               weight_value=0.0, query=table, summary="Table must be schema.table"), []
        schema, name = table.split(".", 1)
        data = await ctx.gateway.warehouse_query("schema_columns", {"schema": schema, "table": name})
        rows = ((data or {}).get("data") or {}).get("rows") or []
        actual_cols = [r.get("column_name") for r in rows]
        expected = params.get("expected_columns")
        ev = EvidenceItem(
            evidence_id=evidence_id("schema", hypothesis_id, table),
            source="warehouse",
            kind="schema_columns",
            query=f"schema_columns {schema}.{name}",
            time_range={},
            value={"columns": rows, "column_names": actual_cols, "expected_columns": expected},
            summary=f"Observed {len(actual_cols)} columns for {table}.",
        )
        if expected and isinstance(expected, list):
            expected_set = set(expected)
            actual_set = set(actual_cols)
            missing = sorted(expected_set - actual_set)
            extra = sorted(actual_set - expected_set)
            if missing or extra:
                ev.summary = f"Schema diff detected for {table}. missing={missing} extra={extra}"
                return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                                   status=CheckResultStatus.SUPPORTS, source_kind=self.source_kind, weight_name="schema_diff",
                                   weight_value=0.6, query=ev.query, value=ev.value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
            ev.summary = f"No schema diff for {table} vs expected columns."
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.REFUTES, source_kind=self.source_kind, weight_name="weak_refute", weight_value=-0.25,
                               query=ev.query, value=ev.value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
        # No expected list: just report observed schema (neutral evidence)
        status = CheckResultStatus.UNAVAILABLE
        if not rows:
            status = CheckResultStatus.SUPPORTS
            ev.summary = f"Table {table} has no columns / not found."
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=status, source_kind=self.source_kind, weight_name="schema_diff", weight_value=0.6,
                               query=ev.query, value=ev.value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="schema_diff", weight_value=0.0,
                           query=ev.query, value=ev.value, summary=ev.summary + " No expected_columns provided; schema recorded as evidence only.",
                           evidence_ids=[ev.evidence_id]), [ev]


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
