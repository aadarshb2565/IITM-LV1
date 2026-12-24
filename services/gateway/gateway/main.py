from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime, timezone
from typing import Any

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

app = FastAPI(title="Investigator Gateway", version="0.1.0")

TOKEN = os.environ.get("GATEWAY_TOKEN", "")
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
LOKI_URL = os.environ.get("LOKI_URL", "http://loki:3100")
AIRFLOW_URL = os.environ.get("AIRFLOW_URL", "http://airflow-webserver:8080")
AIRFLOW_USER = os.environ.get("AIRFLOW_USER", "admin")
AIRFLOW_PASSWORD = os.environ.get("AIRFLOW_PASSWORD", "admin")
FAKE_GCS_URL = os.environ.get("FAKE_GCS_URL", "http://fake-gcs:4443")
CHANGE_LOG_URL = os.environ.get("CHANGE_LOG_URL", "http://change-log:8103")
WAREHOUSE_READER_URL = os.environ.get("WAREHOUSE_READER_URL", "http://warehouse-reader:8091")
TOPOLOGY_PATH = os.environ.get("TOPOLOGY_PATH", "/config/topology.yaml")
PIPELINE_REPO = os.environ.get("PIPELINE_REPO", "/opt/pipeline_repo")
LLM_PROVIDER_DEFAULT = os.environ.get("LLM_PROVIDER", "mock")
LLM_MODEL_DEFAULT = os.environ.get("LLM_MODEL", "mock-deterministic")

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
ANTHROPIC_BASE_URL = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_BASE_URL = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434")

# Comma-separated allowlists (optional). Empty means "allow configured provider defaults".
ALLOWED_LLM_PROVIDERS = {p.strip() for p in os.environ.get("ALLOWED_LLM_PROVIDERS", "anthropic,openai,gemini,ollama,mock").split(",") if p.strip()}
ALLOWED_LLM_MODELS = {m.strip() for m in os.environ.get("ALLOWED_LLM_MODELS", "").split(",") if m.strip()}

PROM_QUERY_RE = re.compile(r"^[A-Za-z0-9_\-:={}()\[\]\"',.+*/\s<>!=~]+$")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_./-]{0,127}$")


def _auth(authorization: str | None) -> None:
    if not TOKEN:
        raise HTTPException(status_code=500, detail="gateway token not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    if authorization.removeprefix("Bearer ").strip() != TOKEN:
        raise HTTPException(status_code=403, detail="invalid token")


def _client(timeout: float = 10.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/topology")
async def topology(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    try:
        with open(TOPOLOGY_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.get("/prometheus/query")
async def prom_query(query: str = Query(..., min_length=1, max_length=2000), time: str | None = None, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    if not PROM_QUERY_RE.match(query):
        raise HTTPException(status_code=400, detail="query contains disallowed characters")
    params: dict[str, str] = {"query": query}
    if time:
        params["time"] = time
    async with _client() as c:
        r = await c.get(f"{PROMETHEUS_URL}/api/v1/query", params=params)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"prometheus error: {r.text[:500]}")
    return {"source": "prometheus", "query": query, "params": params, "data": r.json()}


@app.get("/prometheus/query_range")
async def prom_query_range(
    query: str = Query(..., min_length=1, max_length=2000),
    start: str = Query(...),
    end: str = Query(...),
    step: str = Query("60s"),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    if not PROM_QUERY_RE.match(query) or not PROM_QUERY_RE.match(step):
        raise HTTPException(status_code=400, detail="query contains disallowed characters")
    params = {"query": query, "start": start, "end": end, "step": step}
    async with _client() as c:
        r = await c.get(f"{PROMETHEUS_URL}/api/v1/query_range", params=params)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"prometheus error: {r.text[:500]}")
    return {"source": "prometheus", "query": query, "params": params, "data": r.json()}


@app.get("/prometheus/alerts")
async def prom_alerts(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    async with _client() as c:
        r = await c.get(f"{PROMETHEUS_URL}/api/v1/alerts")
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"prometheus error: {r.text[:500]}")
    return {"source": "prometheus", "data": r.json()}


@app.get("/loki/query_range")
async def loki_query_range(
    query: str = Query(..., min_length=1, max_length=4000),
    start: str | None = None,
    end: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    direction: str = Query("BACKWARD"),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    if direction not in {"BACKWARD", "FORWARD"}:
        raise HTTPException(status_code=400, detail="invalid direction")
    params: dict[str, Any] = {"query": query, "limit": limit, "direction": direction}
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    async with _client() as c:
        r = await c.get(f"{LOKI_URL}/loki/api/v1/query_range", params=params)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"loki error: {r.text[:500]}")
    return {"source": "loki", "query": query, "params": params, "data": r.json()}


@app.get("/airflow/dags")
async def airflow_dags(limit: int = Query(100, ge=1, le=200), authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    async with _client() as c:
        r = await c.get(f"{AIRFLOW_URL}/api/v1/dags", params={"limit": limit}, auth=(AIRFLOW_USER, AIRFLOW_PASSWORD))
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"airflow error: {r.text[:500]}")
    return {"source": "airflow", "data": r.json()}


@app.get("/airflow/dags/{dag_id}/dagRuns")
async def airflow_dag_runs(dag_id: str, limit: int = Query(25, ge=1, le=100), authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    if not IDENT_RE.match(dag_id):
        raise HTTPException(status_code=400, detail="invalid dag_id")
    async with _client() as c:
        r = await c.get(
            f"{AIRFLOW_URL}/api/v1/dags/{dag_id}/dagRuns",
            params={"limit": limit, "order_by": "-start_date"},
            auth=(AIRFLOW_USER, AIRFLOW_PASSWORD),
        )
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"airflow error: {r.text[:500]}")
    return {"source": "airflow", "dag_id": dag_id, "data": r.json()}


@app.get("/airflow/dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances")
async def airflow_task_instances(dag_id: str, dag_run_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    if not IDENT_RE.match(dag_id) or len(dag_run_id) > 200:
        raise HTTPException(status_code=400, detail="invalid id")
    async with _client() as c:
        r = await c.get(
            f"{AIRFLOW_URL}/api/v1/dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances",
            auth=(AIRFLOW_USER, AIRFLOW_PASSWORD),
        )
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"airflow error: {r.text[:500]}")
    return {"source": "airflow", "dag_id": dag_id, "dag_run_id": dag_run_id, "data": r.json()}


@app.get("/change-log/changes")
async def change_log(
    since: str | None = None,
    until: str | None = None,
    component: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _auth(authorization)
    params: dict[str, Any] = {"limit": limit}
    if since:
        params["since"] = since
    if until:
        params["until"] = until
    if component:
        if not IDENT_RE.match(component):
            raise HTTPException(status_code=400, detail="invalid component")
        params["component"] = component
    async with _client() as c:
        r = await c.get(f"{CHANGE_LOG_URL}/changes", params=params)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"change-log error: {r.text[:500]}")
    return {"source": "change_log", "params": params, "data": r.json()}


class WarehouseQuery(BaseModel):
    template: str = Field(..., min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)


ALLOWED_WAREHOUSE_TEMPLATES = {
    "table_freshness",
    "row_count",
    "null_rate",
    "distinct_count",
    "recent_rows_sample",
    "schema_columns",
    "table_stats",
}


@app.post("/warehouse/query")
async def warehouse_query(body: WarehouseQuery, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    if body.template not in ALLOWED_WAREHOUSE_TEMPLATES:
        raise HTTPException(status_code=400, detail="template not allowed")
    async with _client(timeout=15.0) as c:
        r = await c.post(f"{WAREHOUSE_READER_URL}/query", json={"template": body.template, "params": body.params})
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"warehouse-reader error: {r.text[:700]}")
    return {"source": "warehouse", "template": body.template, "params": body.params, "data": r.json()}


@app.get("/storage/list")
async def storage_list(prefix: str = Query("", max_length=200), limit: int = Query(100, ge=1, le=500), authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    if prefix and not re.match(r"^[A-Za-z0-9_./-]{0,200}$", prefix):
        raise HTTPException(status_code=400, detail="invalid prefix")
    async with _client() as c:
        r = await c.get(f"{FAKE_GCS_URL}/storage/v1/b/landing/o", params={"prefix": prefix})
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"storage error: {r.text[:500]}")
    items = (r.json() or {}).get("items", [])[:limit]
    trimmed = [{"name": it.get("name"), "size": it.get("size"), "updated": it.get("updated")} for it in items]
    return {"source": "storage", "prefix": prefix, "data": {"items": trimmed}}


ISO_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def _git(*args: str, timeout: float = 5.0) -> str:
    try:
        p = subprocess.run(
            ["git", "-C", PIPELINE_REPO, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return p.stdout if p.returncode == 0 else ""
    except Exception:
        return ""


@app.get("/code-diff")
async def code_diff(
    since: str | None = None,
    limit: int = Query(10, ge=1, le=25),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Read-only commit/diff view of the mounted pipeline repository.

    The investigator never has direct repo/shell access; it must call this allowlisted route.
    """
    _auth(authorization)
    if since and not ISO_TIME_RE.match(since):
        raise HTTPException(status_code=400, detail="invalid since timestamp")
    args = ["log", "--date=iso-strict", "--format=%H%x1f%aI%x1f%s", "-n", str(limit)]
    if since:
        args.append(f"--since={since}")
    out = _git(*args)
    commits: list[dict[str, Any]] = []
    for line in out.splitlines():
        if line.count("\x1f") < 2:
            continue
        sha, ts, msg = line.split("\x1f", 2)
        if not SHA_RE.match(sha):
            continue
        diff = _git("show", "--format=", "--unified=1", "--stat", sha)
        files = sorted({m.group(1) for m in re.finditer(r"^diff --git a/(.+?) b/(.+?)$", diff, re.MULTILINE)})
        commits.append({
            "sha": sha,
            "timestamp": ts,
            "message": msg[:300],
            "files": files[:20],
            "diff_excerpt": diff[:2000],
        })
    return {"source": "code_repository", "since": since, "data": {"commits": commits}}


class LLMCompleteRequest(BaseModel):
    provider: str = Field(default_factory=lambda: LLM_PROVIDER_DEFAULT)
    model: str = Field(default_factory=lambda: LLM_MODEL_DEFAULT)
    system: str = Field(..., min_length=1, max_length=20000)
    user: str = Field(..., min_length=1, max_length=30000)
    max_tokens: int = Field(2000, ge=1, le=4000)
    temperature: float = Field(0.0, ge=0.0, le=1.0)


def _model_allowed(model: str) -> bool:
    if not re.match(r"^[A-Za-z0-9._:/-]{1,120}$", model):
        return False
    if ALLOWED_LLM_MODELS:
        return model in ALLOWED_LLM_MODELS
    return True


async def _complete_anthropic(body: LLMCompleteRequest) -> dict[str, Any]:
    if not ANTHROPIC_API_KEY:
        raise HTTPException(status_code=503, detail="ANTHROPIC_API_KEY not configured")
    headers = {
        "x-api-key": ANTHROPIC_API_KEY,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": body.model,
        "max_tokens": body.max_tokens,
        "temperature": body.temperature,
        "system": body.system,
        "messages": [{"role": "user", "content": body.user}],
    }
    async with _client(timeout=60.0) as c:
        r = await c.post(f"{ANTHROPIC_BASE_URL.rstrip('/')}/v1/messages", headers=headers, json=payload)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"llm error: {r.text[:500]}")
    data = r.json()
    text = "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text")
    return {"provider": "anthropic", "model": data.get("model", body.model), "text": text, "usage": data.get("usage", {}), "stop_reason": data.get("stop_reason")}


async def _complete_openai(body: LLMCompleteRequest) -> dict[str, Any]:
    if not OPENAI_API_KEY:
        raise HTTPException(status_code=503, detail="OPENAI_API_KEY not configured")
    headers = {"Authorization": f"Bearer {OPENAI_API_KEY}", "content-type": "application/json"}
    payload = {
        "model": body.model,
        "temperature": body.temperature,
        "max_tokens": body.max_tokens,
        "messages": [
            {"role": "system", "content": body.system},
            {"role": "user", "content": body.user},
        ],
    }
    async with _client(timeout=60.0) as c:
        r = await c.post(f"{OPENAI_BASE_URL.rstrip('/')}/chat/completions", headers=headers, json=payload)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"llm error: {r.text[:500]}")
    data = r.json()
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    text = message.get("content") or ""
    usage = data.get("usage") or {}
    return {"provider": "openai", "model": data.get("model", body.model), "text": text, "usage": usage, "stop_reason": choice.get("finish_reason")}


async def _complete_gemini(body: LLMCompleteRequest) -> dict[str, Any]:
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=503, detail="GEMINI_API_KEY not configured")
    url = f"{GEMINI_BASE_URL.rstrip('/')}/models/{body.model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": body.system}]},
        "contents": [{"role": "user", "parts": [{"text": body.user}]}],
        "generationConfig": {"temperature": body.temperature, "maxOutputTokens": body.max_tokens},
    }
    async with _client(timeout=60.0) as c:
        r = await c.post(url, params={"key": GEMINI_API_KEY}, json=payload)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"llm error: {r.text[:500]}")
    data = r.json()
    text = ""
    for cand in data.get("candidates") or []:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            if "text" in part:
                text += part["text"]
    usage = data.get("usageMetadata") or {}
    return {"provider": "gemini", "model": body.model, "text": text, "usage": usage, "stop_reason": (data.get("candidates") or [{}])[0].get("finishReason")}


async def _complete_ollama(body: LLMCompleteRequest) -> dict[str, Any]:
    # Ollama runs locally; no API key required.
    payload = {
        "model": body.model,
        "stream": False,
        "messages": [
            {"role": "system", "content": body.system},
            {"role": "user", "content": body.user},
        ],
        "options": {"temperature": body.temperature, "num_predict": body.max_tokens},
    }
    async with _client(timeout=120.0) as c:
        r = await c.post(f"{OLLAMA_BASE_URL.rstrip('/')}/api/chat", json=payload)
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"llm error: {r.text[:500]}")
    data = r.json()
    message = data.get("message") or {}
    return {
        "provider": "ollama",
        "model": data.get("model", body.model),
        "text": message.get("content", ""),
        "usage": {"eval_count": data.get("eval_count"), "prompt_eval_count": data.get("prompt_eval_count")},
        "stop_reason": data.get("done_reason"),
    }


@app.post("/llm/complete")
async def llm_complete(body: LLMCompleteRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _auth(authorization)
    if body.provider not in ALLOWED_LLM_PROVIDERS:
        raise HTTPException(status_code=400, detail=f"provider not allowed: {body.provider}")
    if not _model_allowed(body.model):
        raise HTTPException(status_code=400, detail="model not allowed")

    if body.provider == "mock":
        # Offline deterministic response for tests/demo; no external call.
        from json import dumps
        text = dumps({"hypotheses": []})
        return {"provider": "mock", "model": body.model, "text": text, "usage": {}, "stop_reason": "mock"}

    if body.provider == "anthropic":
        return await _complete_anthropic(body)
    if body.provider == "openai":
        return await _complete_openai(body)
    if body.provider == "gemini":
        return await _complete_gemini(body)
    if body.provider == "ollama":
        return await _complete_ollama(body)
    raise HTTPException(status_code=400, detail="unsupported provider")
