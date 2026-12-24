from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem


class TaskRunHistoryCheck:
    check_type = "task_run_history"
    source_kind = "topology"  # orchestration/topology evidence

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        p = spec.params
        dag_id = str(p.get("dag_id") or "").strip()
        if not dag_id:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="task_failure",
                               weight_value=0.0, query="", summary="Missing dag_id param"), []
        data = await ctx.gateway.airflow_dag_runs(dag_id=dag_id, limit=10)
        all_runs = (((data or {}).get("data") or {}).get("dag_runs")) or []
        # Only runs at/after the current baseline boundary are relevant to this incident.
        boundary = _parse_dt(ctx.window_start_iso) if ctx.window_start_iso else None
        runs = []
        for r in all_runs:
            st = _parse_dt(r.get("start_date") or r.get("execution_date"))
            if boundary and st and st < boundary:
                continue
            runs.append(r)
        # summarize states
        states: dict[str, int] = {}
        failed_runs = []
        for r in runs:
            state = str(r.get("state"))
            states[state] = states.get(state, 0) + 1
            if state in {"failed", "upstream_failed"}:
                failed_runs.append({
                    "dag_run_id": r.get("dag_run_id"),
                    "state": state,
                    "start_date": r.get("start_date"),
                    "end_date": r.get("end_date"),
                })
        ev = EvidenceItem(
            evidence_id=evidence_id("task", hypothesis_id, dag_id),
            source="airflow",
            kind="task_run_history",
            query=f"airflow dag_runs {dag_id}",
            time_range={},
            value={"dag_id": dag_id, "states": states, "failed_runs": failed_runs[:5], "total": len(runs)},
            summary=f"Airflow {dag_id}: {len(runs)} runs, states={states}",
        )
        if failed_runs:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.SUPPORTS, source_kind=self.source_kind, weight_name="task_failure",
                               weight_value=0.5, query=ev.query, value=ev.value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]
        if states.get("running") or states.get("queued"):
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="task_failure",
                               weight_value=0.0, query=ev.query, value=ev.value, summary=ev.summary + " Run still in progress.", evidence_ids=[ev.evidence_id]), [ev]
        if runs:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.REFUTES, source_kind=self.source_kind, weight_name="weak_refute", weight_value=-0.25,
                               query=ev.query, value=ev.value, summary=ev.summary + " No failed runs found.", evidence_ids=[ev.evidence_id]), [ev]
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="task_failure", weight_value=0.0,
                           query=ev.query, value=ev.value, summary=ev.summary + " No runs found.", evidence_ids=[ev.evidence_id]), [ev]


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except Exception:
        return None


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
