from __future__ import annotations

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class DependencyHealthCheck:
    check_type = "dependency_health"
    source_kind = "topology"

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        component = str(spec.params.get("component") or "")
        if not component or not ctx.topology.node_exists(component):
            # fall back to trying to use component as service name in symptom
            if not component:
                return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                                   status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="dependency_health_failure",
                                   weight_value=0.0, query="", summary="Missing component"), []
        # For services, look at up metric; for datasets, look at freshness via row_count existence.
        meta = ctx.topology.node_meta(component)
        if meta.get("kind") == "service":
            # Prefer configured up selector; fall back to a generic job-name selector.
            query = next((str(s) for s in (meta.get("signals") or {}).get("metrics", []) if str(s).startswith("up{")),
                         f'up{{job="{component.replace("_", "-")}"}}')
            data = await ctx.gateway.prometheus_query(query=query)
            result = (((data or {}).get("data") or {}).get("data") or {}).get("result") or []
            val = None
            if result:
                try:
                    val = float(result[0].get("value", [0, "0"])[1])
                except Exception:
                    val = None
            ev = EvidenceItem(
                evidence_id=evidence_id("dep", hypothesis_id, component),
                source="prometheus",
                kind="dependency_health",
                query=query,
                time_range={},
                value={"up": val, "raw_result_count": len(result)},
                summary=f"Dependency health {component}: up={val}",
            )
            if val is None:
                return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                                   status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="dependency_health_failure",
                                   weight_value=0.0, query=query, value=ev.value, summary=ev.summary + " (no data)", evidence_ids=[ev.evidence_id]), [ev]
            if val < 1:
                return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                                   status=CheckResultStatus.SUPPORTS, source_kind=self.source_kind, weight_name="dependency_health_failure",
                                   weight_value=0.4, query=query, value=ev.value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.REFUTES, source_kind=self.source_kind, weight_name="weak_refute", weight_value=-0.25,
                               query=query, value=ev.value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
        if meta.get("kind") == "dataset":
            table = meta.get("table")
            if not table or "." not in table:
                return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                                   status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="dependency_health_failure",
                                   weight_value=0.0, query=str(table), summary="Dataset has no table mapping"), []
            schema, name = table.split(".", 1)
            data = await ctx.gateway.warehouse_query("row_count", {"schema": schema, "table": name})
            row = ((data or {}).get("data") or {}).get("rows") or [{}]
            count = row[0].get("row_count")
            ev = EvidenceItem(evidence_id=evidence_id("dep", hypothesis_id, component), source="warehouse", kind="dependency_health",
                              query=f"row_count {table}", time_range={}, value={"row_count": count}, summary=f"Dataset {component} row_count={count}")
            if count is None:
                status = CheckResultStatus.UNAVAILABLE
                w = 0.0
                wn = "dependency_health_failure"
            elif int(count) == 0:
                status = CheckResultStatus.SUPPORTS
                w = 0.4
                wn = "dependency_health_failure"
            else:
                status = CheckResultStatus.REFUTES
                w = -0.25
                wn = "weak_refute"
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=status, source_kind=self.source_kind, weight_name=wn, weight_value=w, query=ev.query, value=ev.value,
                               summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="dependency_health_failure",
                           weight_value=0.0, query=component, summary="Unknown component kind"), []


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
