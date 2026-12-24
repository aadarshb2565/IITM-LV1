from __future__ import annotations

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class ResourceSaturationCheck:
    check_type = "resource_saturation"
    source_kind = "metrics"

    METRIC_MAP = {
        "cpu": '100 - (avg(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)',
        "memory": '(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100',
        "db_connections": 'sum(pg_stat_activity_count)',
        "disk": '(1 - (node_filesystem_avail_bytes{mountpoint="/",fstype!~"tmpfs|overlay"} / node_filesystem_size_bytes{mountpoint="/",fstype!~"tmpfs|overlay"})) * 100',
    }
    THRESHOLDS = {"cpu": 90.0, "memory": 90.0, "db_connections": 90.0, "disk": 90.0}

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        metric = str(spec.params.get("metric") or "cpu")
        query = self.METRIC_MAP.get(metric)
        if not query:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="resource_saturation",
                               weight_value=0.0, query=metric, summary=f"Unsupported resource metric {metric}"), []
        data = await ctx.gateway.prometheus_query(query=query)
        result = (((data or {}).get("data") or {}).get("data") or {}).get("result") or []
        val = None
        if result:
            try:
                val = float(result[0].get("value", [0, "0"])[1])
            except Exception:
                val = None
        threshold = float(spec.params.get("threshold", self.THRESHOLDS.get(metric, 90.0)))
        ev = EvidenceItem(evidence_id=evidence_id("res", hypothesis_id, metric), source="prometheus", kind="resource_saturation",
                          query=query, time_range={}, value={"metric": metric, "value": val, "threshold": threshold},
                          summary=f"Resource {metric}={val} threshold={threshold}")
        if val is None:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="resource_saturation",
                               weight_value=0.0, query=query, value=ev.value, summary=ev.summary + " (no data)", evidence_ids=[ev.evidence_id]), [ev]
        if val >= threshold:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.SUPPORTS, source_kind=self.source_kind, weight_name="resource_saturation",
                               weight_value=0.35, query=query, value=ev.value, summary=ev.summary + " -> saturated", evidence_ids=[ev.evidence_id]), [ev]
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=CheckResultStatus.REFUTES, source_kind=self.source_kind, weight_name="weak_refute", weight_value=-0.25,
                           query=query, value=ev.value, summary=ev.summary + " -> normal", evidence_ids=[ev.evidence_id]), [ev]


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
