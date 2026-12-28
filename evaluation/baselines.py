"""Executable baselines A (logs-in-one-prompt) and B (retrieval+one-prompt).

Both call the same gateway LLM route as the full agent when a real provider is configured,
or a labelled deterministic offline stub when LLM_PROVIDER=mock. Neither uses graph-scoped
typed checks or deterministic scoring. Baseline outputs are scored against the same ground
truth as the full agent.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import yaml

from investigator.knowledge.bm25 import retrieve_for_snapshot
from investigator.redaction import delimit_untrusted, redact_text
from investigator.llm.provider import extract_json, prompt_hash

INVESTIGATOR_URL = os.environ.get("INVESTIGATOR_URL", "http://investigator:8088")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://gateway:8090")
GATEWAY_TOKEN = os.environ.get("GATEWAY_TOKEN", "gateway-local-token")
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "mock")
LLM_MODEL = os.environ.get("LLM_MODEL", "mock-deterministic")
LLM_TEMPERATURE = float(os.environ.get("LLM_TEMPERATURE", "0"))
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "2000"))
LLM_SEED = os.environ.get("LLM_SEED", "") or None

SYSTEM_PROMPTS = {
    "A": (Path("prompts/baseline_logs_v1.txt")).read_text(encoding="utf-8"),
    "B": (Path("prompts/baseline_retrieval_v1.txt")).read_text(encoding="utf-8"),
}


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {GATEWAY_TOKEN}"}


def _get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    with httpx.Client(timeout=20.0) as c:
        r = c.get(f"{GATEWAY_URL}{path}", params=params or {}, headers=_headers())
        r.raise_for_status()
        return r.json()


def _llm(system: str, user: str) -> tuple[str, dict[str, Any]]:
    t0 = time.time()
    if LLM_PROVIDER == "mock":
        text = _mock_baseline(user)
        return text, {"provider": "mock", "model": "mock-deterministic-baseline", "prompt_hash": prompt_hash(system, user),
                      "duration_ms": int((time.time() - t0) * 1000), "sampling": {"temperature": LLM_TEMPERATURE, "seed": LLM_SEED}}
    with httpx.Client(timeout=60.0) as c:
        r = c.post(f"{GATEWAY_URL}/llm/complete", headers=_headers(), json={
            "provider": LLM_PROVIDER, "model": LLM_MODEL, "system": system, "user": user,
            "max_tokens": LLM_MAX_TOKENS, "temperature": LLM_TEMPERATURE,
        })
        r.raise_for_status()
        data = r.json()
    return str(data.get("text", "")), {"provider": data.get("provider"), "model": data.get("model"),
                                       "prompt_hash": prompt_hash(system, user), "usage": data.get("usage", {}),
                                       "duration_ms": int((time.time() - t0) * 1000),
                                       "sampling": {"temperature": LLM_TEMPERATURE, "seed": LLM_SEED}}


def _mock_baseline(user: str) -> str:
    """Deterministic offline stub for A/B (no typed checks, no scoring)."""
    low = user.lower()
    domains = [str(d) for d in (yaml.safe_load(Path("config/domains.yaml").read_text()).get("domains") or [])]
    topology = yaml.safe_load(Path(os.environ.get("TOPOLOGY_PATH", "demo/config/topology.yaml")).read_text())
    nodes = list(topology.get("services", {})) + list(topology.get("datasets", {}))
    keywords = yaml.safe_load(Path("config/domains.yaml").read_text()).get("detection_keywords", {})
    chosen = "other"
    best = 0
    for d, kws in keywords.items():
        score = sum(low.count(str(k)) for k in kws)
        if score > best:
            best, chosen = score, d
    comp = "unknown"
    for n in nodes:
        if n.lower().replace("_", " ") in low or n.replace("_", "-") in low:
            comp = n
            break
    verdict = "REAL" if ("error" in low or "failed" in low or "freshness" in low) else "UNCERTAIN"
    return json.dumps({"verdict": verdict, "failure_domain": chosen if chosen in domains else "other", "component": comp,
                       "root_cause": "Mock baseline heuristic over supplied text", "missing_evidence": ["Structured checks not performed"]})


def deterministic_baseline_confidence(output: dict[str, Any], evidence_count: int) -> float:
    """Code-computed uncalibrated score for baseline outputs (not LLM-set)."""
    evidence_units = 0.0
    if output.get("component") not in {None, "", "unknown"}:
        evidence_units += 0.2
    if output.get("failure_domain") not in {None, "", "other"}:
        evidence_units += 0.2
    evidence_units += min(0.2, 0.05 * max(0, evidence_count))
    if output.get("verdict") == "FALSE_ALARM":
        evidence_units += 0.1
    return round(min(0.7, evidence_units), 6)


def collect_context(baseline: str, *, window_minutes: int = 30) -> dict[str, Any]:
    now = time.time()
    start_ns = int((now - window_minutes * 60) * 1e9)
    end_ns = int(now * 1e9)
    alerts = _get("/prometheus/alerts")
    firing = [a for a in (((alerts.get("data") or {}).get("data") or {}).get("alerts") or []) if a.get("state") == "firing"]
    symptom = "; ".join(f"{a.get('labels', {}).get('alertname', '')} {a.get('labels', {}).get('service', '')} {a.get('annotations', {}).get('summary', '')}" for a in firing[:5]) or "No firing alert"
    logs = _get("/loki/query_range", params={
        "query": '{service=~".+"}',
        "start": str(start_ns), "end": str(end_ns), "limit": 100, "direction": "BACKWARD",
    })
    streams = (((logs.get("data") or {}).get("data") or {}).get("result") or [])
    log_lines = [f"[{s.get('stream', {}).get('service', '?')}] {redact_text(line)[:400]}" for s in streams for _, line in s.get("values", [])][:80]
    topology = yaml.safe_load(Path(os.environ.get("TOPOLOGY_PATH", "demo/config/topology.yaml")).read_text())
    out: dict[str, Any] = {
        "symptom": redact_text(symptom)[:1000],
        "log_count": len(log_lines),
        "logs": log_lines,
        "allowed_domains": yaml.safe_load(Path("config/domains.yaml").read_text()).get("domains", []),
        "topology_nodes": list(topology.get("services", {})) + list(topology.get("datasets", {})),
    }
    if baseline == "B":
        changes = _get("/change-log/changes", params={"since": __import__("datetime").datetime.fromtimestamp(now - window_minutes * 60, __import__("datetime").timezone.utc).isoformat(), "limit": 25})
        out["changes"] = ((changes.get("data") or {}).get("items") or [])[:15]
        out["alerts"] = [{"labels": a.get("labels"), "annotations": a.get("annotations")} for a in firing[:5]]
        out["knowledge"] = retrieve_for_snapshot(os.environ.get("KNOWLEDGE_DIR", "demo/knowledge"), symptom + " " + " ".join(log_lines[:15]), out["topology_nodes"], top_k=5)
    return out


def run_baseline(baseline: str) -> dict[str, Any]:
    assert baseline in {"A", "B"}
    ctx = collect_context(baseline)
    system = SYSTEM_PROMPTS[baseline]
    user = (
        f"Symptom: {ctx['symptom']}\n"
        + delimit_untrusted("logs", json.dumps(ctx["logs"], default=str)[:10000])
        + "\n"
        + (delimit_untrusted("changes", json.dumps(ctx.get("changes", []), default=str)[:3000]) + "\n"
           + delimit_untrusted("knowledge_context_not_evidence", json.dumps(ctx.get("knowledge", []), default=str)[:4000]) + "\n" if baseline == "B" else "")
        + "Allowed failure domains: " + ", ".join(ctx["allowed_domains"]) + "\n"
        + "Allowed topology nodes: " + ", ".join(ctx["topology_nodes"])
    )
    raw, meta = _llm(system, user)
    parsed = extract_json(raw)
    output = {
        "verdict": str(parsed.get("verdict") or "UNCERTAIN").upper(),
        "failure_domain": str(parsed.get("failure_domain") or "other"),
        "component": str(parsed.get("component") or "unknown"),
        "root_cause": str(parsed.get("root_cause") or "")[:500],
        "missing_evidence": [str(x) for x in (parsed.get("missing_evidence") or [])][:5],
    }
    evidence_count = ctx["log_count"] + (len(ctx.get("changes", [])) + len(ctx.get("knowledge", [])) if baseline == "B" else 0)
    return {
        "baseline": baseline,
        "output": output,
        "confidence": deterministic_baseline_confidence(output, evidence_count),
        "confidence_label": "uncalibrated deterministic baseline score",
        "context_counts": {"logs": ctx["log_count"], "changes": len(ctx.get("changes", [])), "knowledge": len(ctx.get("knowledge", []))},
        "llm": meta,
        "prompt_version": "v1",
    }
