from __future__ import annotations

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class DataStatsCheck:
    check_type = "data_stats"
    source_kind = "data"

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        p = spec.params
        table = str(p.get("table") or "")
        metric = str(p.get("metric") or "row_count")
        if "." not in table:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="data_quality_failure",
                               weight_value=0.0, query=table, summary="Table must be schema.table"), []
        schema, name = table.split(".", 1)

        if metric == "row_count":
            data = await ctx.gateway.warehouse_query("row_count", {"schema": schema, "table": name})
            row = _first_row(data)
            value = row.get("row_count")
            observed = float(value) if value is not None else None
        elif metric == "null_rate":
            column = str(p.get("column") or "")
            if not column:
                return _missing("column", hypothesis_id, spec)
            data = await ctx.gateway.warehouse_query("null_rate", {"schema": schema, "table": name, "column": column})
            row = _first_row(data)
            observed = float(row.get("null_rate")) if row.get("null_rate") is not None else None
            value = row
        elif metric == "freshness_minutes":
            ts_col = str(p.get("timestamp_column") or "")
            if not ts_col:
                return _missing("timestamp_column", hypothesis_id, spec)
            data = await ctx.gateway.warehouse_query("table_freshness", {"schema": schema, "table": name, "timestamp_column": ts_col})
            row = _first_row(data)
            observed = float(row.get("age_minutes")) if row.get("age_minutes") is not None else None
            value = row
        elif metric == "distinct_count":
            column = str(p.get("column") or "")
            if not column:
                return _missing("column", hypothesis_id, spec)
            data = await ctx.gateway.warehouse_query("distinct_count", {"schema": schema, "table": name, "column": column})
            row = _first_row(data)
            observed = float(row.get("distinct_count")) if row.get("distinct_count") is not None else None
            value = row
        else:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="data_quality_failure",
                               weight_value=0.0, query=f"{table}:{metric}", summary=f"Unsupported metric {metric}"), []

        ev = EvidenceItem(
            evidence_id=evidence_id("data", hypothesis_id, table, metric, str(p)),
            source="warehouse",
            kind="data_stats",
            query=f"data_stats {table} {metric}",
            time_range={},
            value=value,
            summary=f"{table} {metric}={observed}",
        )

        min_expected = p.get("min_expected")
        max_expected = p.get("max_expected")
        if observed is None:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="data_quality_failure",
                               weight_value=0.0, query=ev.query, value=value, summary=ev.summary + " (no value)", evidence_ids=[ev.evidence_id]), [ev]

        violated = False
        if min_expected is not None and observed < float(min_expected):
            violated = True
        if max_expected is not None and observed > float(max_expected):
            violated = True

        if min_expected is None and max_expected is None:
            # No threshold: record as evidence only.
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="data_quality_failure",
                               weight_value=0.0, query=ev.query, value=value, summary=ev.summary + " (no threshold; evidence only)",
                               evidence_ids=[ev.evidence_id]), [ev]

        if violated:
            ev.summary += f" violates expected range [{min_expected}, {max_expected}]"
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.SUPPORTS, source_kind=self.source_kind, weight_name="data_quality_failure",
                               weight_value=0.55, query=ev.query, value=value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
        ev.summary += f" within expected range [{min_expected}, {max_expected}]"
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=CheckResultStatus.REFUTES, source_kind=self.source_kind, weight_name="weak_refute", weight_value=-0.25,
                           query=ev.query, value=value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]


def _first_row(data):
    rows = ((data or {}).get("data") or {}).get("rows") or []
    return rows[0] if rows else {}


def _missing(field: str, hypothesis_id: str, spec: CheckSpec):
    return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type="data_stats",
                       status=CheckResultStatus.UNAVAILABLE, source_kind="data", weight_name="data_quality_failure", weight_value=0.0,
                       query="", summary=f"Missing {field}"), []


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
