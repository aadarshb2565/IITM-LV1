from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from investigator.redaction import redact_text

logger = logging.getLogger("investigator.llm")
_RETRYABLE_AI_STATUS = {502, 503, 504}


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
        # Retry once (2 attempts total) on transient gateway/provider failures.
        last_error = ""
        data: dict[str, Any] = {}
        for attempt in range(1, 3):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as c:
                    r = await c.post(f"{self.gateway_url}/llm/complete", headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_error = f"timeout/transport ({type(e).__name__}): {redact_text(str(e))}"
                logger.warning("AI call failed via gateway attempt=%d/2 upstream_status=timeout reason=%s", attempt, last_error)
                if attempt == 2:
                    raise RuntimeError(last_error) from e
                continue
            if r.status_code < 400:
                data = r.json()
                break
            upstream_status, reason = _gateway_failure(r)
            last_error = f"HTTP {r.status_code} upstream_status={upstream_status} reason={reason}"
            logger.warning("AI call failed via gateway attempt=%d/2 %s", attempt, last_error)
            if r.status_code not in _RETRYABLE_AI_STATUS or attempt == 2:
                raise RuntimeError(last_error)
        usage = data.get("usage", {}) or {}
        return LLMResponse(
            text=str(data.get("text", "")).strip(),
            model=data.get("model", self.model),
            provider=data.get("provider", self.provider),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            raw={"stop_reason": data.get("stop_reason"), "usage": usage, "via": "gateway"},
        )


def _gateway_failure(r: httpx.Response) -> tuple[int, str]:
    """Extract the upstream status and a redacted reason from a gateway error response."""
    try:
        detail = (r.json() or {}).get("detail")
    except Exception:
        detail = None
    if isinstance(detail, dict):
        status = detail.get("upstream_status") or r.status_code
        reason = detail.get("reason") or detail.get("message") or r.text
    else:
        status = r.status_code
        reason = detail or r.text
    return int(status) if str(status).isdigit() else r.status_code, redact_text(str(reason))[:300]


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


def _resource_metric(component: str, signals: dict[str, dict[str, list[str]]]) -> str | None:
    """Infer a built-in resource metric from the installation's configured signal selectors."""
    joined = " ".join(str(s) for s in (signals.get(component, {}).get("metrics") or []))
    if "pg_stat_activity_count" in joined:
        return "db_connections"
    if "node_cpu" in joined:
        return "cpu"
    if "node_memory" in joined:
        return "memory"
    if "node_filesystem" in joined:
        return "disk"
    return None

def _mock_response(user: str) -> str:
    ctx = _parse_context(user)
    if "results" in ctx:
        return json.dumps({"add_hypotheses": [], "add_checks": [], "reject": [], "missing_evidence": []})

    allowed_domains = [str(d) for d in (ctx.get("allowed_failure_domains") or [])]
    allowed_checks = set(str(c) for c in (ctx.get("allowed_check_types") or []))
    nodes = [str(n) for n in (ctx.get("topology_nodes") or [])]
    signals = ctx.get("topology_signals") or {}
    detection = ctx.get("detection") or {}
    defaults = ctx.get("defaults") or {}
    timestamp_column = defaults.get("timestamp_column") or None
    freshness_max_age = defaults.get("freshness_max_age_minutes") or 60
    snapshot = ctx.get("snapshot") or {}

    # Fix-proposal context: the LLM is asked to recommend a fix, not hypotheses.
    if "top_hypothesis" in ctx:
        evidence = ctx.get("evidence") or []
        has_code_diff = any(str(e.get("kind")) == "code_diff_correlation" for e in evidence)
        top = ctx.get("top_hypothesis") or {}
        component = str(top.get("component", "unknown"))
        top_evidence_ids = top.get("evidence_ids", [])

        if has_code_diff:
            # Return a code_revert with a mock unified diff reversing the correlated change.
            mock_diff = (
                f"diff --git a/{component} b/{component}\n"
                f"@@ -1 +1 @@\n"
                f"-old_line\n"
                f"+new_line\n"
            )
            return json.dumps({
                "summary": f"Revert the correlated change in {component}.",
                "proposed_changes": [{
                    "change_type": "code_revert",
                    "target": component,
                    "diff": mock_diff,
                    "summary": f"Revert the correlated change in {component}.",
                    "steps": [
                        f"Review the correlated change in {component}.",
                        "Review the reversed patch (review required; NOT applied).",
                        "Have a human review and approve the exact patch before any file is changed.",
                    ],
                    "evidence_ids": top_evidence_ids,
                    "protected": False,
                    "risks": ["The proposed patch is based on observed code-diff and must be reviewed by a human."],
                }],
                "risks": ["Proposed fix is based on observed code-diff evidence; human review required."],
                "impact_if_no_action": "The symptom is likely to continue.",
                "validation_before": ["Confirm the correlated commit and review the exact patch."],
                "validation_after": ["Confirm the symptom clears and no new errors appear."],
                "validation_success": ["The affected task completes without the previous error."],
                "rollback_steps": ["Restore the previous known-good version from version control (human action)."],
                "rollback_irreversible": ["Downstream data written after an approved fix may need manual correction."],
                "confidence_note": "Code-diff evidence is available; the correlated change can be reverted.",
            })
        return json.dumps({
            "summary": "Rotate the expired upstream API credential (human action).",
            "proposed_changes": [{
                "change_type": "manual_step",
                "target": "upstream API credential",
                "diff": None,
                "summary": "Rotate the expired upstream API credential in the credential store.",
                "steps": [
                    "Open the credential store and confirm the upstream API credential is expired.",
                    "Rotate the upstream API credential and store the new value.",
                    "Update the connector configuration to use the new credential.",
                    "Confirm the upstream alert clears and ingestion resumes.",
                ],
                "evidence_ids": [],
                "protected": True,
                "risks": ["Credential rotation could briefly disrupt upstream ingestion."],
            }],
            "risks": ["Requires human action; not automated.", "Credential rotation could briefly disrupt upstream ingestion."],
            "impact_if_no_action": "Upstream API ingestion continues to fail with authentication errors.",
            "validation_before": ["Confirm the new credential value out of band before updating the connector."],
            "validation_after": ["Confirm upstream alerts clear and ingestion resumes."],
            "validation_success": ["Upstream task runs succeed without authentication errors."],
            "rollback_steps": ["If ingestion breaks after rotation, re-check the credential value and connector config."],
            "rollback_irreversible": ["Credentials cannot be un-rotated; the previous value is lost."],
            "confidence_note": "No correlated code commit exists; the cause is an expired credential requiring manual rotation."
        })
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
    # Compete several generic failure families from the configured domain list rather than
    # encoding domain or kind preferences for any particular installation.
    domain_order = list(dict.fromkeys(
        detection_domains + [d for d in allowed_domains if d not in {"other"}]
    ))[:5]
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
            if not tables or not timestamp_column:
                return None
            table = next(iter(tables))
            return {**base, "params": {"table": table, "timestamp_column": timestamp_column, "max_age_minutes": freshness_max_age}}
        if check_type == "data_stats":
            if not tables:
                return None
            table = next(iter(tables))
            ds_params: dict[str, Any] = {"table": table, "metric": "row_count"}
            if timestamp_column:
                ds_params["timestamp_column"] = timestamp_column
            return {**base, "params": ds_params}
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
            metric = _resource_metric(component, signals)
            return {**base, "params": {"metric": metric}} if metric else None
        if check_type == "metric_baseline":
            query = _signal_for(component, signals, "metrics")
            if not query:
                return None
            return {**base, "params": {"query": query, "direction": "either"}}
        return None

    def pick_component(idx: int) -> str:
        for c in change_components:
            if c in nodes:
                return c
        return candidates[idx % len(candidates)] if candidates else "unknown"

    hypotheses: list[dict[str, Any]] = []
    for idx, domain in enumerate(domain_order[:5]):
        component = pick_component(idx)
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
