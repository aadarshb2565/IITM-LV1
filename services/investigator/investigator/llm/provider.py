from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx


@dataclass
class LLMResponse:
    text: str
    model: str
    provider: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    raw: dict[str, Any] | None = None


class LLMProvider(Protocol):
    name: str
    model: str

    async def complete(self, *, system: str, user: str, max_tokens: int, temperature: float) -> LLMResponse: ...


class GatewayLLMProvider:
    """Routes LLM calls through the gateway so the investigator never needs direct internet/credentials."""

    name = "gateway"

    def __init__(self, provider: str, model: str, timeout: float = 45.0, gateway_url: str | None = None, gateway_token: str | None = None):
        self.provider = provider
        self.model = model
        self.timeout = timeout
        self.gateway_url = (gateway_url or os.environ.get("GATEWAY_URL") or "").rstrip("/")
        self.gateway_token = gateway_token or os.environ.get("GATEWAY_TOKEN", "")

    async def complete(self, *, system: str, user: str, max_tokens: int, temperature: float) -> LLMResponse:
        if not self.gateway_url or not self.gateway_token:
            raise RuntimeError("Gateway LLM route not configured (GATEWAY_URL/GATEWAY_TOKEN)")
        headers = {"Authorization": f"Bearer {self.gateway_token}", "content-type": "application/json"}
        payload = {
            "provider": self.provider,
            "model": self.model,
            "system": system,
            "user": user,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(f"{self.gateway_url}/llm/complete", headers=headers, json=payload)
            r.raise_for_status()
            data = r.json()
        usage = data.get("usage", {}) or {}
        return LLMResponse(
            text=str(data.get("text", "")).strip(),
            model=data.get("model", self.model),
            provider=data.get("provider", self.provider),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            raw={"stop_reason": data.get("stop_reason"), "usage": usage, "via": "gateway"},
        )


class MockProvider:
    """Deterministic, config/topology-driven offline provider (not a diagnosis engine).

    It uses only the structured context supplied by the engine: allowed domains,
    allowed check types, topology nodes/signals and observed snapshot values.
    No environment-specific service or table names live in this module.
    """

    name = "mock"

    def __init__(self, model: str = "mock-deterministic"):
        self.model = model

    async def complete(self, *, system: str, user: str, max_tokens: int, temperature: float) -> LLMResponse:
        text = _mock_response(user)
        return LLMResponse(text=text, model=self.model, provider=self.name, input_tokens=None, output_tokens=None, raw={"mock": True})


def get_provider(provider: str, model: str, api_key: str | None = None) -> LLMProvider:
    # All real providers route through the gateway for credential/network isolation.
    if provider in {"anthropic", "openai", "gemini", "ollama"}:
        return GatewayLLMProvider(provider=provider, model=model)
    if provider == "mock":
        return MockProvider(model=model)
    return MockProvider(model=f"unsupported-{provider}")


def prompt_hash(system: str, user: str) -> str:
    h = hashlib.sha256()
    h.update(system.encode("utf-8"))
    h.update(b"\n---\n")
    h.update(user.encode("utf-8"))
    return h.hexdigest()[:16]


def extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("No JSON object found in LLM response")


# Generic descriptions for the versioned failure-domain taxonomy in config/domains.yaml.
DOMAIN_TEMPLATES: dict[str, tuple[str, list[str], list[str]]] = {
    "pipeline_failure": (
        "Orchestration or scheduling stalled the pipeline, leaving downstream data unrefreshed.",
        ["orchestration stall", "downstream artifacts not refreshed", "observed symptom"],
        ["task_run_history", "freshness", "change_correlation"],
    ),
    "schema_or_contract_change": (
        "An upstream schema or payload contract changed and broke a downstream expectation.",
        ["upstream contract change", "schema or column mismatch", "observed symptom"],
        ["schema_diff", "change_correlation", "log_pattern"],
    ),
    "sql_or_transformation_error": (
        "A transformation definition or SQL error prevented successful model execution.",
        ["transformation defect", "task or model failure", "observed symptom"],
        ["log_pattern", "task_run_history", "change_correlation", "code_diff_correlation"],
    ),
    "service_degradation_or_misconfiguration": (
        "A backing service or database dependency degraded or was misconfigured.",
        ["dependency degradation", "failed queries or requests", "observed symptom"],
        ["dependency_health", "resource_saturation", "log_pattern"],
    ),
    "authentication_permissions_connectivity": (
        "Authentication, permissions, or network connectivity to a dependency failed.",
        ["credential or connectivity failure", "dependency errors", "observed symptom"],
        ["log_pattern", "dependency_health", "change_correlation"],
    ),
    "infrastructure_or_config_change": (
        "An infrastructure or configuration change altered expected runtime behavior.",
        ["infrastructure or config change", "runtime failure", "observed symptom"],
        ["change_correlation", "code_diff_correlation", "dependency_health", "log_pattern"],
    ),
    "api_failure_rate_limit_or_dependency": (
        "An upstream API returned errors or rate limits and disrupted ingestion.",
        ["upstream API errors", "ingestion failure", "observed symptom"],
        ["log_pattern", "dependency_health", "change_correlation"],
    ),
    "bad_source_data": (
        "Upstream emitted invalid or anomalous records that violated data quality expectations.",
        ["bad source records", "quality or constraint failure", "observed symptom"],
        ["data_stats", "schema_diff", "log_pattern"],
    ),
    "framework_or_application_defect": (
        "An application or framework defect caused unexpected runtime errors.",
        ["application defect", "error logs", "observed symptom"],
        ["log_pattern", "task_run_history", "change_correlation"],
    ),
    "other": (
        "Cause is not yet narrowed down by the available signals.",
        ["unknown cause", "observed symptom"],
        ["change_correlation", "log_pattern", "dependency_health"],
    ),
}


def _parse_context(user: str) -> dict[str, Any]:
    try:
        idx = user.find("{")
        if idx < 0:
            return {}
        obj, _ = json.JSONDecoder().raw_decode(user[idx:])
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _signal_for(component: str, signals: dict[str, dict[str, list[str]]], key: str, prefix: str = "") -> str | None:
    for sig in signals.get(component, {}).get(key, []) or []:
        s = str(sig)
        if prefix and prefix in s:
            # Extract label value from configured selector such as service=<name>.
            return s.split(prefix, 1)[1].split(",", 1)[0].strip().strip('"')
        if s:
            return s
    return None


def _mock_response(user: str) -> str:
    ctx = _parse_context(user)
    if "results" in ctx:
        return json.dumps({"add_hypotheses": [], "add_checks": [], "reject": [], "missing_evidence": []})

    allowed_domains = [str(d) for d in (ctx.get("allowed_failure_domains") or [])]
    allowed_checks = set(str(c) for c in (ctx.get("allowed_check_types") or []))
    nodes = [str(n) for n in (ctx.get("topology_nodes") or [])]
    kinds = {str(k): str(v) for k, v in (ctx.get("topology_kinds") or {}).items()}
    signals = ctx.get("topology_signals") or {}
    detection = ctx.get("detection") or {}
    snapshot = ctx.get("snapshot") or {}
    seeds = [str(s) for s in (snapshot.get("seeds") or []) if str(s) in nodes]
    neighborhood = [str(n) for n in (snapshot.get("neighborhood") or []) if str(n) in nodes]
    candidates = list(dict.fromkeys(seeds + neighborhood + nodes))
    symptom = str((ctx.get("incident") or {}).get("symptom_summary") or "")
    change_components = list(dict.fromkeys(
        [str(c.get("component")) for c in (snapshot.get("changes") or []) if isinstance(c, dict) and c.get("component")]
    ))

    # Derive context-specific parameters purely from observed snapshot/topology values.
    dag_ids = list(dict.fromkeys(
        [str(r.get("dag_id")) for r in (snapshot.get("dag_runs") or []) if isinstance(r, dict) and r.get("dag_id")]
        + [str(a.get("labels", {}).get("dag_id")) for a in (snapshot.get("alerts") or []) if isinstance(a, dict) and a.get("labels", {}).get("dag_id")]
    ))
    tables: dict[str, list[str]] = {}
    for entry in (snapshot.get("schemas") or []) + (snapshot.get("data_stats") or []):
        if isinstance(entry, dict) and entry.get("table") and "." in str(entry["table"]):
            cols = entry.get("columns") or []
            tables[str(entry["table"])] = [str(c.get("column_name")) for c in cols if isinstance(c, dict) and c.get("column_name")] if cols and isinstance(cols[0], dict) else [str(c) for c in cols]
    detection_domains = [str(d) for d in (detection.get("failure_domains") or []) if str(d) in allowed_domains]
    domain_order = list(dict.fromkeys(detection_domains + [d for d in allowed_domains if d != "other"]))[:4]
    # Always compete several generic failure families rather than collapsing to a single cause.
    padding = ["pipeline_failure", "sql_or_transformation_error", "schema_or_contract_change",
               "service_degradation_or_misconfiguration", "api_failure_rate_limit_or_dependency"]
    for d in padding:
        if len(domain_order) >= 5:
            break
        if d in allowed_domains and d not in domain_order:
            domain_order.append(d)
    if not domain_order:
        domain_order = ["other"]

    def build_check(check_type: str, component: str, domain: str) -> dict[str, Any] | None:
        if check_type not in allowed_checks:
            return None
        base = {"check_type": check_type, "purpose": f"Test {domain} hypothesis", "expected": "either"}
        if check_type == "change_correlation":
            # Prefer the hypothesis component when it has a correlated change; otherwise
            # query unfiltered so evidence is not prematurely discarded.
            c = component if component in change_components else None
            return {**base, "params": {"component": c, "window_minutes": 120}}
        if check_type == "code_diff_correlation":
            return {**base, "params": {"window_minutes": 120}}
        if check_type == "log_pattern":
            service = _signal_for(component, signals, "logs", "service=")
            if not service:
                return None
            return {**base, "params": {"service": service, "pattern": "error", "window_minutes": 120}}
        if check_type == "task_run_history":
            if not dag_ids:
                return None
            return {**base, "params": {"dag_id": dag_ids[0]}}
        if check_type == "freshness":
            if not tables:
                return None
            table = next(iter(tables))
            return {**base, "params": {"table": table, "timestamp_column": "updated_at", "max_age_minutes": 60}}
        if check_type == "data_stats":
            if not tables:
                return None
            table = next(iter(tables))
            return {**base, "params": {"table": table, "metric": "row_count"}}
        if check_type == "schema_diff":
            if not tables:
                return None
            table = next(iter(tables))
            cols = tables[table]
            params: dict[str, Any] = {"table": table}
            if cols:
                params["expected_columns"] = cols
            return {**base, "params": params}
        if check_type == "dependency_health":
            if not component:
                return None
            return {**base, "params": {"component": component}}
        if check_type == "resource_saturation":
            return {**base, "params": {"metric": "db_connections"}}
        if check_type == "metric_baseline":
            query = _signal_for(component, signals, "metrics")
            if not query:
                return None
            return {**base, "params": {"query": query, "direction": "either"}}
        return None

    # Prefer nodes whose configured kind fits the failure domain, then observed change components,
    # then topology seeds/neighborhood. No environment-specific names are encoded here.
    kind_preferences: dict[str, list[str]] = {
        "pipeline_failure": ["orchestrator"],
        "schema_or_contract_change": ["http_api", "table"],
        "sql_or_transformation_error": ["transformation", "orchestrator"],
        "service_degradation_or_misconfiguration": ["postgres", "object_storage", "http_api"],
        "authentication_permissions_connectivity": ["postgres", "http_api"],
        "infrastructure_or_config_change": ["orchestrator", "postgres"],
        "api_failure_rate_limit_or_dependency": ["http_api", "object_storage"],
        "bad_source_data": ["http_api", "table"],
        "framework_or_application_defect": ["http_api", "orchestrator"],
        "other": [],
    }

    def pick_component(domain: str, idx: int) -> str:
        for kind in kind_preferences.get(domain, []):
            for c in candidates:
                if kinds.get(c) == kind:
                    return c
        for c in change_components:
            if c in nodes:
                return c
        return candidates[idx % len(candidates)] if candidates else "unknown"

    hypotheses: list[dict[str, Any]] = []
    for idx, domain in enumerate(domain_order[:5]):
        component = pick_component(domain, idx)
        template = DOMAIN_TEMPLATES.get(domain, DOMAIN_TEMPLATES["other"])
        mechanism, chain, preferred = template
        chain_full = chain[:-1] + ([symptom[:160]] if symptom else [chain[-1]])
        checks: list[dict[str, Any]] = []
        seen_types: set[str] = set()
        for ctype in list(preferred) + sorted(allowed_checks):
            if len(checks) >= 4:
                break
            if ctype in seen_types:
                continue
            spec = build_check(ctype, component, domain)
            if spec:
                seen_types.add(ctype)
                checks.append(spec)
        if not checks:
            spec = build_check("change_correlation", component, domain)
            if spec:
                checks.append(spec)
        hypotheses.append({
            "hypothesis_id": f"H{idx + 1}",
            "component": component,
            "failure_domain": domain,
            "mechanism": mechanism,
            "causal_chain": chain_full,
            "disconfirming_check": "Healthy dependency signals, no correlated changes, and passing data checks.",
            "checks": checks,
        })
    return json.dumps({"hypotheses": hypotheses})
