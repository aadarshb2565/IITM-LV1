from __future__ import annotations

import time
from typing import Any

import httpx

from investigator.models import ToolCallRecord
from investigator.redaction import redact_obj


class GatewayClient:
    def __init__(self, base_url: str, token: str, audit_sink=None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.audit_sink = audit_sink  # async callable(record, raw_result)

    async def _call(self, tool: str, method: str, path: str, *, params: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        t0 = time.time()
        err = None
        data: dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=20.0) as c:
                r = await c.request(
                    method,
                    f"{self.base_url}{path}",
                    params=params,
                    json=json_body,
                    headers={"Authorization": f"Bearer {self.token}"},
                )
                r.raise_for_status()
                data = r.json()
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            data = {"error": err}
        duration_ms = int((time.time() - t0) * 1000)
        record = ToolCallRecord(
            call_id=f"tc_{int(t0*1000)}_{abs(hash(tool))%10000}",
            tool=tool,
            args=redact_obj({"method": method, "path": path, "params": params or {}, "json": json_body or {}}),
            result_summary=_summarize(data),
            error=err,
            duration_ms=duration_ms,
        )
        if self.audit_sink:
            await self.audit_sink(record, data)
        if err:
            raise RuntimeError(err)
        return data

    async def topology(self) -> dict[str, Any]:
        return await self._call("gateway.topology", "GET", "/topology")

    async def prometheus_query(self, query: str, time: str | None = None) -> dict[str, Any]:
        params = {"query": query}
        if time:
            params["time"] = time
        return await self._call("prometheus.query", "GET", "/prometheus/query", params=params)

    async def prometheus_query_range(self, query: str, start: str, end: str, step: str = "60s") -> dict[str, Any]:
        return await self._call("prometheus.query_range", "GET", "/prometheus/query_range", params={"query": query, "start": start, "end": end, "step": step})

    async def prometheus_alerts(self) -> dict[str, Any]:
        return await self._call("prometheus.alerts", "GET", "/prometheus/alerts")

    async def loki_query_range(self, query: str, start: str | None = None, end: str | None = None, limit: int = 100, direction: str = "BACKWARD") -> dict[str, Any]:
        params: dict[str, Any] = {"query": query, "limit": limit, "direction": direction}
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        return await self._call("loki.query_range", "GET", "/loki/query_range", params=params)

    async def airflow_dags(self) -> dict[str, Any]:
        return await self._call("airflow.dags", "GET", "/airflow/dags")

    async def airflow_dag_runs(self, dag_id: str, limit: int = 25) -> dict[str, Any]:
        return await self._call("airflow.dag_runs", "GET", f"/airflow/dags/{dag_id}/dagRuns", params={"limit": limit})

    async def airflow_task_instances(self, dag_id: str, dag_run_id: str) -> dict[str, Any]:
        return await self._call("airflow.task_instances", "GET", f"/airflow/dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances")

    async def change_log(self, since: str | None = None, until: str | None = None, component: str | None = None, limit: int = 100) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if since:
            params["since"] = since
        if until:
            params["until"] = until
        if component:
            params["component"] = component
        return await self._call("change_log.list", "GET", "/change-log/changes", params=params)

    async def warehouse_query(self, template: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._call(f"warehouse.{template}", "POST", "/warehouse/query", json_body={"template": template, "params": params})

    async def storage_list(self, prefix: str = "", limit: int = 100) -> dict[str, Any]:
        return await self._call("storage.list", "GET", "/storage/list", params={"prefix": prefix, "limit": limit})

    async def code_diff(self, since: str | None = None, limit: int = 10) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if since:
            params["since"] = since
        return await self._call("code_diff.list", "GET", "/code-diff", params=params)


def _summarize(data: dict[str, Any]) -> str:
    if not isinstance(data, dict):
        return str(type(data))
    if "error" in data:
        return f"error={data['error']}"
    if "data" in data and isinstance(data["data"], dict):
        inner = data["data"]
        if "status" in inner:
            return f"status={inner.get('status')} keys={list(inner.keys())[:5]}"
        if "items" in inner:
            return f"items={len(inner.get('items') or [])}"
    if "rows" in data.get("data", {}):
        return f"rows={data['data'].get('row_count')}"
    return f"keys={list(data.keys())[:6]}"
