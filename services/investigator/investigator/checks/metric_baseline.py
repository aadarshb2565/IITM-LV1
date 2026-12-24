from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class MetricBaselineCheck:
    check_type = "metric_baseline"
    source_kind = "metrics"

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        params = spec.params
        query = str(params.get("query") or "").strip()
        if not query:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="metric_baseline_deviation",
                               weight_value=0.0, query="", summary="Missing query param", error="missing_query"), []

        now = datetime.now(timezone.utc)
        baseline_min = int(params.get("baseline_window_minutes", 60))
        anomaly_min = int(params.get("anomaly_window_minutes", 10))
        direction = params.get("direction", "either")
        start = (now - timedelta(minutes=baseline_min)).isoformat()
        end = now.isoformat()
        step = "60s" if baseline_min <= 120 else "300s"
        data = await ctx.gateway.prometheus_query_range(query=query, start=start, end=end, step=step)
        result = (((data or {}).get("data") or {}).get("data") or {}).get("result") or []
        if not result:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="metric_baseline_deviation",
                               weight_value=0.0, query=query, time_range={"start": start, "end": end}, value={"series": 0},
                               summary="No metric series returned"), []

        # Use first series; compute baseline vs anomaly window mean.
        series = result[0]
        values = [(float(ts), float(val)) for ts, val in series.get("values", []) if _is_num(val)]
        if len(values) < 5:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="metric_baseline_deviation",
                               weight_value=0.0, query=query, time_range={"start": start, "end": end}, value={"points": len(values)},
                               summary="Not enough metric points for baseline comparison"), []

        cutoff = now.timestamp() - anomaly_min * 60
        baseline = [v for ts, v in values if ts < cutoff]
        anomaly = [v for ts, v in values if ts >= cutoff]
        if not baseline or not anomaly:
            # fallback split
            split = max(1, int(len(values) * 0.7))
            baseline, anomaly = [v for _, v in values[:split]], [v for _, v in values[split:]]

        b_mean = _mean(baseline)
        b_std = _std(baseline, b_mean)
        a_mean = _mean(anomaly)
        delta = a_mean - b_mean
        z = delta / b_std if b_std > 1e-9 else (0.0 if abs(delta) < 1e-9 else math.copysign(10.0, delta))

        supports = False
        refutes = False
        if abs(z) >= 2.0:
            if direction == "up":
                supports = z >= 2.0
                refutes = z <= -2.0
            elif direction == "down":
                supports = z <= -2.0
                refutes = z >= 2.0
            else:
                supports = True
        elif abs(z) < 0.5:
            refutes = True

        ev = EvidenceItem(
            evidence_id=evidence_id("metric", hypothesis_id, query, start, end),
            source="prometheus",
            kind="metric_baseline",
            query=query,
            time_range={"start": start, "end": end, "step": step, "baseline_window_minutes": baseline_min, "anomaly_window_minutes": anomaly_min},
            value={"baseline_mean": b_mean, "baseline_std": b_std, "anomaly_mean": a_mean, "z_score": z, "direction": direction, "points": len(values)},
            summary=f"Metric baseline comparison z={z:.2f} (baseline={b_mean:.3f}, anomaly={a_mean:.3f})",
        )
        status = CheckResultStatus.SUPPORTS if supports else CheckResultStatus.REFUTES if refutes else CheckResultStatus.UNAVAILABLE
        weight_name = "metric_baseline_deviation" if supports else "refuting_evidence" if refutes else "metric_baseline_deviation"
        weight_value = 0.45 if supports else -0.6 if refutes else 0.0
        if status == CheckResultStatus.UNAVAILABLE:
            # ambiguous; don't count as support
            summary = f"Ambiguous metric deviation z={z:.2f}; not counted as support."
        else:
            summary = ev.summary
        return make_result(
            check_id=_cid(hypothesis_id, spec),
            hypothesis_id=hypothesis_id,
            check_type=self.check_type,
            status=status,
            source_kind=self.source_kind,
            weight_name=weight_name,
            weight_value=weight_value,
            query=query,
            time_range=ev.time_range,
            value=ev.value,
            summary=summary,
            evidence_ids=[ev.evidence_id],
        ), [ev]


def _is_num(v: Any) -> bool:
    try:
        float(v)
        return True
    except Exception:
        return False


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs: list[float], mean: float) -> float:
    if len(xs) < 2:
        return 0.0
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return math.sqrt(var)


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
