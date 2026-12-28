from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from investigator.checks.base import CheckContext
from investigator.checks.registry import CheckRegistry
from investigator.config import Settings
from investigator.connectors.gateway_client import GatewayClient
from investigator.engine.fix_validation import (
    cited_evidence_ids,
    declared_targets_from_topology,
    protected_areas_from_architecture,
    validate_fix_proposal,
)
from investigator.engine.remediation import build_remediation
from investigator.engine.scoring import score_hypotheses
from investigator.engine.topology import TopologyGraph
from investigator.knowledge.bm25 import retrieve_for_snapshot
from investigator.llm.client import LLMClient
from investigator.llm.provider import get_provider
from investigator.models import (
    AlertSignal,
    CausalLink,
    CheckResultStatus,
    CheckSpec,
    DetectionResult,
    DiagnosisReport,
    DiagnosisStatus,
    EvidenceItem,
    FailureDomain,
    FixProposal,
    Hypothesis,
    Incident,
    IncidentRun,
    IncidentState,
    LLMCallRecord,
    Severity,
    TimelineEvent,
    ToolCallRecord,
    Verdict,
)
from investigator.redaction import delimit_untrusted, redact_obj, redact_text
from investigator.startup_validation import select_relevant_docs, validate_startup_config
from investigator.storage.db import IncidentStore

logger = logging.getLogger("investigator.engine")


class InvestigatorEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        validated = validate_startup_config(settings)
        self.architecture = validated.architecture.text
        self.store = IncidentStore(settings.investigator_db)
        self.registry = CheckRegistry()
        self.topology = TopologyGraph.from_config(validated.topology)
        self.scoring_cfg = validated.scoring
        self.domains_cfg = validated.domains
        self.llm_cfg = validated.llm
        self._lock = asyncio.Lock()

    def _admin_docs(self, terms: list[str]) -> str:
        return select_relevant_docs(self.settings.admin_docs_dir, terms)

    async def init(self) -> None:
        await self.store.init()

    def _gateway(self, incident_id: str, run: IncidentRun) -> GatewayClient:
        async def sink(record: ToolCallRecord, raw: dict[str, Any]) -> None:
            run.tool_calls.append(record)
            await self.store.append_audit(
                ts=record.timestamp.isoformat(), kind="tool_call", incident_id=incident_id, run_id=run.run_id,
                payload={"tool": record.tool, "args": record.args, "summary": record.result_summary, "error": record.error, "duration_ms": record.duration_ms},
            )
        return GatewayClient(self.settings.gateway_url, self.settings.gateway_token, audit_sink=sink)

    async def handle_alertmanager(self, payload: dict[str, Any]) -> dict[str, Any]:
        alerts = payload.get("alerts") or []
        results = []
        for a in alerts:
            sig = AlertSignal(
                fingerprint=str(a.get("fingerprint") or _fingerprint(a)),
                status=str(a.get("status") or "firing"),
                starts_at=_parse_dt(a.get("startsAt")),
                ends_at=_parse_dt(a.get("endsAt")),
                labels={str(k): str(v) for k, v in (a.get("labels") or {}).items()},
                annotations={str(k): str(v) for k, v in (a.get("annotations") or {}).items()},
                generator_url=a.get("generatorURL"),
            )
            incident = await self._intake(sig)
            results.append({"incident_id": incident.incident_id, "dedupe_key": incident.dedupe_key, "state": incident.state})
            if sig.status.lower() == "firing":
                debounce = float(self.scoring_cfg.get("detection", {}).get("debounce_seconds", 0))
                asyncio.create_task(self._safe_run(incident.incident_id, debounce_seconds=debounce))
            else:
                await self._mark_resolved(incident.incident_id, sig)
                # A soft-severity alert that resolves may be a transient false alarm.
                # Re-evaluate live detection signals so the resolution is reflected in the verdict.
                if str(sig.labels.get("severity", "")).lower() in {"", "low", "warning", "info"}:
                    asyncio.create_task(self._safe_run(incident.incident_id, debounce_seconds=0))
        return {"accepted": True, "count": len(results), "incidents": results}

    async def _safe_run(self, incident_id: str, debounce_seconds: float = 0.0) -> None:
        try:
            # Short debounce lets transient flapping alerts resolve before classification;
            # real faults persist and are unaffected.
            if debounce_seconds > 0:
                await asyncio.sleep(debounce_seconds)
            await self.run_investigation(incident_id)
        except Exception as e:
            await self.store.append_audit(ts=datetime.now(UTC).isoformat(), kind="engine_error", incident_id=incident_id, run_id=None,
                                          payload={"error": f"{type(e).__name__}: {e}"})

    async def _intake(self, sig: AlertSignal) -> Incident:
        async with self._lock:
            dedupe = self._dedupe_key(sig)
            existing = await self.store.find_open_by_dedupe(dedupe)
            now = datetime.now(UTC)
            if existing:
                inc = Incident.model_validate(existing)
                inc.alerts.append(sig)
                inc.updated_at = now
                inc.last_seen_at = sig.starts_at or now
                inc.symptom_summary = self._symptom_summary(inc)
                await self.store.upsert_incident(json.loads(inc.model_dump_json()))
                await self.store.append_audit(ts=now.isoformat(), kind="alert_deduped", incident_id=inc.incident_id, run_id=None,
                                              payload={"fingerprint": sig.fingerprint, "status": sig.status})
                return inc
            incident_id = f"inc_{now.strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"
            inc = Incident(
                incident_id=incident_id,
                dedupe_key=dedupe,
                state=IncidentState.OPEN,
                title=sig.labels.get("alertname") or sig.annotations.get("summary") or "incident",
                alerts=[sig],
                created_at=now,
                updated_at=now,
                first_seen_at=sig.starts_at or now,
                last_seen_at=sig.starts_at or now,
                symptom_summary="",
            )
            inc.symptom_summary = self._symptom_summary(inc)
            await self.store.upsert_incident(json.loads(inc.model_dump_json()))
            await self.store.append_audit(ts=now.isoformat(), kind="incident_opened", incident_id=inc.incident_id, run_id=None,
                                          payload={"dedupe_key": dedupe, "fingerprint": sig.fingerprint, "title": inc.title})
            return inc

    async def _mark_resolved(self, incident_id: str, sig: AlertSignal) -> None:
        raw = await self.store.get_incident(incident_id)
        if not raw:
            return
        inc = Incident.model_validate(raw)
        inc.resolved_at = sig.ends_at or datetime.now(UTC)
        inc.updated_at = datetime.now(UTC)
        inc.state = IncidentState.CLOSED
        await self.store.upsert_incident(json.loads(inc.model_dump_json()))
        await self.store.append_audit(ts=inc.updated_at.isoformat(), kind="alert_resolved", incident_id=incident_id, run_id=None,
                                      payload={"fingerprint": sig.fingerprint})

    def _dedupe_key(self, sig: AlertSignal) -> str:
        labels = sig.labels
        parts = [labels.get("alertname", ""), labels.get("service", ""), labels.get("dag_id", ""), labels.get("table", "")]
        base = "|".join(parts).strip("|")
        return base or sig.fingerprint

    def _symptom_summary(self, inc: Incident) -> str:
        labels = {}
        ann = {}
        for a in inc.alerts[-5:]:
            labels.update(a.labels)
            ann.update(a.annotations)
        parts = [f"alert={labels.get('alertname','unknown')}"]
        for k in ["service", "component", "dag_id", "task_id", "table", "severity"]:
            if labels.get(k):
                parts.append(f"{k}={labels[k]}")
        if ann.get("summary"):
            parts.append(f"summary={ann['summary']}")
        if ann.get("description"):
            parts.append(f"description={ann['description']}")
        return "; ".join(parts)[:1000]

    async def run_investigation(self, incident_id: str) -> DiagnosisReport:
        raw = await self.store.get_incident(incident_id)
        if not raw:
            raise ValueError(f"incident not found: {incident_id}")
        inc = Incident.model_validate(raw)
        inc.state = IncidentState.INVESTIGATING
        inc.updated_at = datetime.now(UTC)
        await self.store.upsert_incident(json.loads(inc.model_dump_json()))

        run = IncidentRun(run_id=f"run_{uuid.uuid4().hex[:12]}", incident_id=incident_id, model=self.settings.llm_model,
                          prompt_versions=self.llm_cfg.get("prompt_versions", {}),
                          sampling={"temperature": self.settings.llm_temperature, "max_tokens": self.settings.llm_max_tokens, "seed": self.settings.llm_seed or None},
                          config_versions={"scoring": self.scoring_cfg.get("version"), "domains": len(self.domains_cfg.get("domains", []))})
        await self.store.save_run(json.loads(run.model_dump_json()))

        gateway = self._gateway(incident_id, run)
        evidence: list[EvidenceItem] = []
        evidence_ids: set[str] = set()

        async def add_evidence(ev: EvidenceItem) -> None:
            if ev.evidence_id in evidence_ids:
                return
            evidence_ids.add(ev.evidence_id)
            ev = EvidenceItem.model_validate(redact_obj(ev.model_dump()))
            evidence.append(ev)
            await self.store.save_evidence(incident_id, json.loads(ev.model_dump_json()))

        try:
            # Resolve baseline-reset boundary first so Detect cannot be contaminated by prior runs.
            boundary = await self._baseline_boundary(gateway, inc)

            # DETECT
            detection = await self._detect(inc, gateway, add_evidence, run, boundary)
            run.decision_trace.append({"step": "detect", "result": detection.model_dump()})

            if detection.verdict == Verdict.FALSE_ALARM:
                report = await self._build_report(inc, run, detection, [], {}, evidence, inconclusive=False, status=DiagnosisStatus.DIAGNOSED,
                                            missing=["No persistent fault signature; alert may be transient/noise."])
                report.confidence = max(0.5, detection.confidence)
                report.confidence_explanation = "False alarm classification based on available signals; not a root-cause diagnosis."
                await self._finalize(inc, run, report)
                return report

            # TRIAGE
            snapshot = await self._triage(inc, gateway, add_evidence, run, boundary)
            run.decision_trace.append({"step": "triage", "summary": {k: (len(v) if isinstance(v, list) else str(type(v))) for k, v in snapshot.items()}})

            # HYPOTHESISE
            hypotheses = await self._propose(inc, detection, snapshot, run)
            run.decision_trace.append({"step": "hypothesize", "count": len(hypotheses), "hypotheses": [h.model_dump() for h in hypotheses]})

            # TEST + REFINE
            results_by_h: dict[str, list] = {h.hypothesis_id: [] for h in hypotheses}
            max_rounds = int(self.scoring_cfg.get("limits", {}).get("max_refinement_rounds", 2))
            max_tool_calls = int(self.scoring_cfg.get("limits", {}).get("max_tool_calls", 40))
            for round_idx in range(max_rounds + 1):
                await self._run_checks(hypotheses, results_by_h, gateway, inc, snapshot, add_evidence, run, max_tool_calls, boundary)
                ranked, score_expl = score_hypotheses(hypotheses, results_by_h, self.scoring_cfg)
                run.decision_trace.append({"step": "score", "round": round_idx, "explanation": score_expl})
                if round_idx >= max_rounds or len(run.llm_calls) >= int(self.scoring_cfg.get("limits", {}).get("max_llm_calls", 8)):
                    break
                # refine if inconclusive
                if not score_expl.get("inconclusive"):
                    break
                hypotheses = await self._refine(hypotheses, results_by_h, evidence, snapshot, run)
                for h in hypotheses:
                    results_by_h.setdefault(h.hypothesis_id, [])

            ranked, score_expl = score_hypotheses(hypotheses, results_by_h, self.scoring_cfg)
            report = await self._build_report(inc, run, detection, ranked, score_expl, evidence, inconclusive=bool(score_expl.get("inconclusive")),
                                        status=DiagnosisStatus.INCONCLUSIVE if score_expl.get("inconclusive") else DiagnosisStatus.DIAGNOSED,
                                        missing=self._missing_evidence(ranked, results_by_h))
            await self._finalize(inc, run, report)
            return report
        except Exception as e:
            run.status = "failed"
            run.error = f"{type(e).__name__}: {e}"
            run.completed_at = datetime.now(UTC)
            await self.store.save_run(json.loads(run.model_dump_json()))
            # publish evidence collected so far
            detection = DetectionResult(verdict=Verdict.UNCERTAIN, severity=Severity.MEDIUM, failure_domains=[FailureDomain.OTHER], summary=f"Investigation failed: {type(e).__name__}")
            report = self._build_report(inc, run, detection, [], {}, evidence, inconclusive=True, status=DiagnosisStatus.FAILED,
                                        missing=["Investigation failed before completion; see run error and collected evidence."])
            report.run_metadata["error"] = run.error
            await self._finalize(inc, run, report, failed=True)
            return report

    async def _detect(self, inc: Incident, gateway: GatewayClient, add_evidence, run: IncidentRun, boundary: str | None = None) -> DetectionResult:
        # Gather minimal detection signals: alert persistence/count, recent firing alerts, change correlation.
        labels = inc.alerts[-1].labels if inc.alerts else {}
        alert_name = labels.get("alertname", "unknown")
        firing_count = sum(1 for a in inc.alerts if a.status.lower() == "firing")
        resolved_count = sum(1 for a in inc.alerts if a.status.lower() == "resolved")
        now = datetime.now(UTC)
        boundary_dt = _parse_dt(boundary) if boundary else None
        window_start_dt = max(now - timedelta(minutes=30), boundary_dt) if boundary_dt else (now - timedelta(minutes=30))
        window_start = window_start_dt.isoformat()
        changes = {}
        try:
            changes = await gateway.change_log(since=window_start, limit=20)
        except Exception:
            changes = {"data": {"items": []}}
        change_items = ((changes.get("data") or {}).get("items") or [])
        ev = EvidenceItem(evidence_id=f"ev_detect_{inc.incident_id}", source="investigator", kind="detection",
                          query="alert persistence + recent changes", time_range={"start": window_start, "end": now.isoformat()},
                          value={"firing_count": firing_count, "resolved_count": resolved_count, "recent_changes": len(change_items), "alert": alert_name},
                          summary=f"Detection: firing_count={firing_count} resolved_count={resolved_count} recent_changes={len(change_items)}")
        await add_evidence(ev)

        # Domain classification from generic keyword taxonomy in config/domains.yaml.
        symptom = (inc.symptom_summary or "").lower()
        domains: list[FailureDomain] = []
        def add(d: FailureDomain):
            if d not in domains:
                domains.append(d)

        for domain_name, keywords in (self.domains_cfg.get("detection_keywords") or {}).items():
            try:
                domain = FailureDomain(domain_name)
            except ValueError:
                continue
            if any(str(k).lower() in symptom for k in keywords or []):
                add(domain)
        if not domains:
            add(FailureDomain.OTHER)

        # Live read-only detection signals: current firing alerts and recent orchestration failures.
        # A transient alert that self-resolves without hard failure signatures is a false alarm;
        # a persistent unexplained symptom is carried forward to hypothesis scoring (INCONCLUSIVE possible).
        active_alerts = []
        try:
            live = await gateway.prometheus_alerts()
            active_alerts = [a for a in (((live.get("data") or {}).get("data") or {}).get("alerts") or []) if a.get("state") == "firing"]
        except Exception:
            pass
        still_firing = any(
            (a.get("labels") or {}).get("alertname") == alert_name
            and all((a.get("labels") or {}).get(k) == v for k, v in labels.items() if k in {"service", "table", "dag_id"})
            for a in active_alerts
        )
        # Only *recent* failed runs after the baseline-reset boundary count as an active hard failure;
        # stale history must not contaminate a new transient/ambiguous symptom.
        recent_cutoff = max(now - timedelta(minutes=5), boundary_dt) if boundary_dt else (now - timedelta(minutes=5))
        failed_tasks = 0
        for dag_id in (self.topology.setting("orchestration", "dag_ids", []) or []):
            try:
                runs = await gateway.airflow_dag_runs(str(dag_id), limit=8)
                for r in (((runs.get("data") or {}).get("dag_runs")) or []):
                    if r.get("state") != "failed":
                        continue
                    started = _parse_dt(r.get("start_date") or r.get("execution_date"))
                    if started and started >= recent_cutoff:
                        failed_tasks += 1
            except Exception:
                pass
        hard_failure = failed_tasks > 0 or any(str((a.get("labels") or {}).get("severity", "")).lower() in {"high", "critical"} for a in active_alerts)
        soft_severity = str(labels.get("severity", "")).lower() in {"", "low", "warning", "info"}
        ev2 = EvidenceItem(
            evidence_id=f"ev_detect_signals_{inc.incident_id}",
            source="prometheus",
            kind="detection_signals",
            query="live firing alerts + orchestration task state",
            time_range={"start": window_start, "end": now.isoformat()},
            value={
                "still_firing": still_firing,
                "active_alerts": [{"alertname": (a.get("labels") or {}).get("alertname"), "severity": (a.get("labels") or {}).get("severity")} for a in active_alerts[:10]],
                "failed_tasks": failed_tasks,
                "hard_failure": hard_failure,
            },
            summary=f"Detection signals: still_firing={still_firing}, failed_tasks={failed_tasks}, hard_failure={hard_failure}",
        )
        await add_evidence(ev2)

        is_false_alarm = (not hard_failure) and soft_severity and (resolved_count >= 1 or not still_firing)
        verdict = Verdict.FALSE_ALARM if is_false_alarm else Verdict.REAL if firing_count >= 1 else Verdict.UNCERTAIN
        downstream = "unknown"
        # derive downstream impact from topology if service label exists
        comp = labels.get("service") or labels.get("component") or labels.get("table")
        if comp and self.topology.node_exists(comp):
            downstream = self.topology.blast_radius(comp).get("impact", "unknown")
        severity = self._compute_severity(domains, downstream, symptom)
        confidence = 0.7 if verdict == Verdict.REAL else 0.6 if verdict == Verdict.FALSE_ALARM else 0.4
        return DetectionResult(verdict=verdict, severity=severity, failure_domains=domains, summary=inc.symptom_summary or alert_name,
                               evidence_ids=[ev.evidence_id, ev2.evidence_id], downstream_impact=downstream, confidence=confidence)

    def _compute_severity(self, domains: list[FailureDomain], downstream: str, symptom: str) -> Severity:
        if downstream == "high":
            return Severity.HIGH
        if FailureDomain.AUTHENTICATION_PERMISSIONS_CONNECTIVITY in domains and downstream in {"high", "medium"}:
            return Severity.CRITICAL
        if "corrupt" in symptom:
            return Severity.CRITICAL
        if downstream == "medium":
            return Severity.MEDIUM
        if downstream == "low":
            return Severity.LOW
        # default by domain
        if any(d in domains for d in [FailureDomain.PIPELINE_FAILURE, FailureDomain.SERVICE_DEGRADATION_OR_MISCONFIGURATION]):
            return Severity.MEDIUM
        return Severity.LOW

    async def _baseline_boundary(self, gateway: GatewayClient, inc: Incident) -> str:
        """Find the last generic baseline-reset marker so prior scenarios cannot leak evidence."""
        now = datetime.now(UTC)
        onset = inc.first_seen_at or now
        since = (min(onset, now) - timedelta(minutes=180)).isoformat()
        boundary: datetime | None = None
        try:
            data = await gateway.change_log(since=since, limit=200)
            for c in ((data or {}).get("data") or {}).get("items") or []:
                if isinstance(c, dict) and str(c.get("change_type", "")).lower() == "reset":
                    ts = _parse_dt(c.get("timestamp"))
                    if ts and (boundary is None or ts > boundary):
                        boundary = ts
        except Exception:
            pass
        if boundary is None:
            boundary = onset - timedelta(minutes=10)
        return boundary.isoformat()

    async def _triage(self, inc: Incident, gateway: GatewayClient, add_evidence, run: IncidentRun, boundary_iso: str | None = None) -> dict[str, Any]:
        labels = inc.alerts[-1].labels if inc.alerts else {}
        seeds = [v for k in ["service", "component", "table", "dataset"] if (v := labels.get(k))]
        # also parse table-like tokens from symptom using configured schema names
        schemas = set(str(s) for s in (self.topology.setting("orchestration", "schemas", []) or []))
        for token in inc.symptom_summary.replace("=", " ").replace(",", " ").split():
            if "." in token and token.lower().split(".")[0] in schemas:
                seeds.append(token.lower())
        # map dataset table names to topology nodes
        mapped = []
        for s in seeds:
            if self.topology.node_exists(s):
                mapped.append(s)
            else:
                for name, meta in {**self.topology.datasets}.items():
                    if meta.get("table") == s:
                        mapped.append(name)
        if not mapped:
            mapped = self.topology.candidate_components_for_symptom(inc.symptom_summary)[:3]
        neighborhood = self.topology.neighborhood(mapped, max_depth=3)
        blast = [self.topology.blast_radius(s) for s in mapped[:3]]

        # snapshot
        snapshot: dict[str, Any] = {"seeds": mapped, "neighborhood": neighborhood, "blast_radius": blast}
        now = datetime.now(UTC)
        start = (now - timedelta(minutes=60)).isoformat()
        if boundary_iso:
            try:
                start = max(start, boundary_iso)
            except Exception:
                pass
        end = now.isoformat()

        # prom alerts
        try:
            alerts = await gateway.prometheus_alerts()
            snapshot["alerts"] = ((alerts.get("data") or {}).get("data") or {}).get("alerts", [])[:20]
        except Exception as e:
            snapshot["alerts_error"] = str(e)

        # recent logs for mapped services (service selectors come from topology config)
        log_samples = []
        for node in mapped[:3]:
            svc = self.topology.log_service(node)
            if not svc:
                continue
            query = f'{{service="{svc}"}} |= "error"'
            try:
                logs = await gateway.loki_query_range(query=query, start=start, end=end, limit=30)
                streams = (((logs.get("data") or {}).get("data") or {}).get("result") or [])
                count = sum(len(s.get("values", [])) for s in streams)
                samples = []
                for s in streams:
                    for _, line in s.get("values", [])[:3]:
                        samples.append(line[:300])
                log_samples.append({"node": node, "query": query, "count": count, "samples": samples[:3]})
            except Exception:
                continue
        snapshot["log_samples"] = log_samples

        # task runs (DAG IDs from topology config)
        snapshot["dag_runs"] = []
        for dag_id in (self.topology.setting("orchestration", "dag_ids", []) or []):
            try:
                runs = await gateway.airflow_dag_runs(str(dag_id), limit=10)
                snapshot["dag_runs"].extend((((runs.get("data") or {}).get("dag_runs")) or [])[:10])
            except Exception as e:
                snapshot["dag_runs_error"] = str(e)

        # changes
        try:
            changes = await gateway.change_log(since=start, limit=20)
            snapshot["changes"] = ((changes.get("data") or {}).get("items") or [])[:20]
        except Exception as e:
            snapshot["changes_error"] = str(e)

        # schema for neighborhood datasets
        schema_info = []
        for node in neighborhood:
            meta = self.topology.node_meta(node)
            if meta.get("kind") == "dataset" and meta.get("table") and "." in meta["table"]:
                schema, table = meta["table"].split(".", 1)
                try:
                    cols = await gateway.warehouse_query("schema_columns", {"schema": schema, "table": table})
                    schema_info.append({"node": node, "table": meta["table"], "columns": (((cols.get("data") or {}).get("rows")) or [])})
                except Exception:
                    continue
        snapshot["schemas"] = schema_info

        # freshness/stats for key marts
        stats = []
        for node in neighborhood:
            meta = self.topology.node_meta(node)
            if meta.get("kind") == "dataset" and meta.get("table") and "." in meta["table"]:
                schema, table = meta["table"].split(".", 1)
                try:
                    ts_col = self.topology.setting("orchestration", "timestamp_column")
                    if not ts_col:
                        continue
                    fresh = await gateway.warehouse_query("table_freshness", {"schema": schema, "table": table, "timestamp_column": str(ts_col)})
                    stats.append({"node": node, "table": meta["table"], "freshness": (((fresh.get("data") or {}).get("rows")) or [None])[0]})
                except Exception:
                    continue
        snapshot["data_stats"] = stats

        ev = EvidenceItem(evidence_id=f"ev_triage_{inc.incident_id}", source="investigator", kind="triage_snapshot",
                          query="topology+metrics+logs+tasks+schema+freshness+changes", time_range={"start": start, "end": end},
                          value={"seeds": mapped, "neighborhood_size": len(neighborhood), "log_services": [x['node'] for x in log_samples], "changes": len(snapshot.get('changes', []))},
                          summary=f"Triage snapshot: seeds={mapped} neighborhood={len(neighborhood)} changes={len(snapshot.get('changes', []))}")
        await add_evidence(ev)
        return snapshot

    async def _propose(self, inc: Incident, detection: DetectionResult, snapshot: dict[str, Any], run: IncidentRun) -> list[Hypothesis]:
        provider_name = self.settings.llm_provider
        provider = get_provider(provider_name, self.settings.llm_model, self.settings.anthropic_api_key)
        admin_docs = self._admin_docs(
            [inc.title, inc.symptom_summary] + [str(v) for a in inc.alerts for v in a.labels.values()]
        )
        client = LLMClient(provider, str(self.settings.prompts_dir), self.llm_cfg.get("prompt_versions", {}),
                           max_tokens=self.settings.llm_max_tokens, temperature=self.settings.llm_temperature,
                           architecture=self.architecture, admin_docs=admin_docs)
        kn_hits = retrieve_for_snapshot(
            self.settings.knowledge_dir,
            f"{inc.symptom_summary} {' '.join(' '.join(x.get('samples', [])) for x in snapshot.get('log_samples', []))}"[:2000],
            snapshot.get("neighborhood") or [],
            top_k=4,
        )
        await self.store.append_audit(ts=datetime.now(UTC).isoformat(), kind="knowledge_retrieval",
                                      incident_id=inc.incident_id, run_id=run.run_id,
                                      payload={"method": "bm25", "neighborhood": snapshot.get("neighborhood") or [],
                                               "chunks": [{"chunk_id": h["chunk_id"], "score": h["score"]} for h in kn_hits],
                                               "note": "Retrieved text is LLM context, not evidence."})
        context = self._llm_context(inc, detection, snapshot, kn_hits)
        try:
            hypotheses, rec, _raw = await client.propose(context=context)
            run.llm_calls.append(rec)
            await self.store.append_audit(ts=rec.timestamp.isoformat(), kind="llm_call", incident_id=inc.incident_id, run_id=run.run_id, payload=rec.model_dump())
        except Exception as e:
            # Fallback: deterministic/mock proposal so system still produces a report.
            # Mark the run so the report and UI clearly disclose that no live AI diagnosis ran.
            reason = redact_text(f"{type(e).__name__}: {e}")[:300]
            run.llm_fallback = True
            run.llm_fallback_reason = reason
            logger.warning("AI proposal failed; using rule-based fallback: %s", reason)
            run.llm_calls.append(LLMCallRecord(call_id=f"llm_err_{uuid.uuid4().hex[:8]}", purpose="propose_hypotheses", provider=provider.name,
                                               model=self.settings.llm_model, prompt_version="v1", prompt_hash="error",
                                               temperature=self.settings.llm_temperature, max_tokens=self.settings.llm_max_tokens,
                                               status="error", error=reason))
            mock_provider = get_provider("mock", "mock-fallback")
            mock_client = LLMClient(mock_provider, str(self.settings.prompts_dir), self.llm_cfg.get("prompt_versions", {}),
                                    max_tokens=self.settings.llm_max_tokens, temperature=0.0,
                                    architecture=self.architecture, admin_docs=admin_docs)
            hypotheses, rec2, _ = await mock_client.propose(context=context)
            rec2.purpose = "propose_hypotheses_fallback"
            run.llm_calls.append(rec2)
            await self.store.append_audit(ts=rec2.timestamp.isoformat(), kind="llm_call", incident_id=inc.incident_id, run_id=run.run_id, payload=rec2.model_dump())

        return self._validate_hypotheses(hypotheses, snapshot)

    def _llm_context(self, inc: Incident, detection: DetectionResult, snapshot: dict[str, Any], knowledge_hits: list[dict[str, Any]] | None = None) -> str:
        allowed_domains = self.domains_cfg.get("domains", [])
        allowed_checks = self.registry.allowed_types()
        nodes = self.topology.nodes()[:60]
        # Compact the snapshot so the JSON payload stays valid and within token limits.
        compact_snapshot = {
            "seeds": (snapshot.get("seeds") or [])[:5],
            "neighborhood": (snapshot.get("neighborhood") or [])[:20],
            "alerts": [{"labels": a.get("labels"), "annotations": {"summary": (a.get("annotations") or {}).get("summary")}}
                       for a in (snapshot.get("alerts") or [])[:5]],
            "log_samples": [{"node": x.get("node"), "count": x.get("count"), "samples": [str(s)[:180] for s in (x.get("samples") or [])[:2]]}
                            for x in (snapshot.get("log_samples") or [])[:3]],
            "dag_runs": (snapshot.get("dag_runs") or [])[:5],
            "changes": [{"component": c.get("component"), "change_type": c.get("change_type"), "summary": str(c.get("summary"))[:200]}
                        for c in (snapshot.get("changes") or [])[:10]],
            "schemas": [{"node": s.get("node"), "table": s.get("table"), "columns": [str(c)[:80] for c in (s.get("columns") or [])[:15]]}
                        for s in (snapshot.get("schemas") or [])[:5]],
            "data_stats": (snapshot.get("data_stats") or [])[:5],
        }
        payload = {
            "incident": {"incident_id": inc.incident_id, "title": inc.title, "symptom_summary": inc.symptom_summary[:600]},
            "detection": detection.model_dump(),
            "allowed_failure_domains": allowed_domains,
            "allowed_check_types": allowed_checks,
            "topology_nodes": nodes,
            "topology_kinds": {n: m.get("kind") for n, m in self.topology.services.items()},
            "topology_signals": self.topology.signals(),
            "defaults": {
                "timestamp_column": self.topology.setting("orchestration", "timestamp_column"),
                "freshness_max_age_minutes": self.topology.setting("orchestration", "freshness_max_age_minutes"),
            },
            "snapshot": redact_obj(compact_snapshot),
        }
        kn_text = "\n".join(
            f"--- {h['path']} (BM25={h['score']}, reviewed={h['reviewed']}) ---\n{h['text'][:800]}"
            for h in (knowledge_hits or [])[:3]
        )[:3000]
        return (
            "Propose hypotheses for this incident.\n"
            + json.dumps(payload, default=str)
            + "\n\n"
            + delimit_untrusted("snapshot_log_samples", json.dumps(compact_snapshot.get("log_samples", []), default=str)[:2500])
            + "\n"
            + delimit_untrusted("recent_changes", json.dumps(compact_snapshot.get("changes", []), default=str)[:2000])
            + "\n"
            + delimit_untrusted("knowledge_context_not_evidence", kn_text)
        )

    def _validate_hypotheses(self, hypotheses: list[Hypothesis], snapshot: dict[str, Any]) -> list[Hypothesis]:
        allowed_domains = set(self.domains_cfg.get("domains", []))
        allowed_checks = set(self.registry.allowed_types())
        nodes = set(self.topology.nodes())
        out: list[Hypothesis] = []
        seen: set[str] = set()
        for h in hypotheses[:6]:
            if h.hypothesis_id in seen:
                h.hypothesis_id = f"{h.hypothesis_id}_{len(out)+1}"
            seen.add(h.hypothesis_id)
            if h.failure_domain.value not in allowed_domains:
                h.failure_domain = FailureDomain.OTHER
            if h.component not in nodes:
                # try to map by table name
                mapped = None
                for name, meta in self.topology.datasets.items():
                    if meta.get("table") == h.component:
                        mapped = name
                        break
                h.component = mapped or (snapshot.get("seeds", ["unknown"])[0] if snapshot.get("seeds") else "unknown")
            clean_checks = []
            for c in h.checks[:4]:
                if c.check_type in allowed_checks:
                    clean_checks.append(c)
            if not clean_checks:
                clean_checks = [CheckSpec(check_type="change_correlation", params={"window_minutes": 120}, purpose="Default change-correlation check")]
            h.checks = clean_checks
            out.append(h)
        if not out:
            seed = (snapshot.get("seeds") or self.topology.nodes() or ["unknown"])[0]
            out = [Hypothesis(hypothesis_id="H_fallback", component=seed,
                              failure_domain=FailureDomain.OTHER, mechanism="Fallback hypothesis due to invalid LLM output.",
                              causal_chain=["unknown cause", "observed symptom"],
                              checks=[CheckSpec(check_type="change_correlation", params={"window_minutes": 120})], source="system")]
        return out[:6]

    async def _run_checks(self, hypotheses: list[Hypothesis], results_by_h: dict[str, list], gateway: GatewayClient, inc: Incident, snapshot: dict[str, Any], add_evidence, run: IncidentRun, max_tool_calls: int, boundary_iso: str | None = None) -> None:
        ctx = CheckContext(gateway=gateway, topology=self.topology, incident_id=inc.incident_id, now_iso=datetime.now(UTC).isoformat(), symptom_text=inc.symptom_summary, evidence_sink=add_evidence, window_start_iso=boundary_iso)
        for h in hypotheses:
            if h.hypothesis_id == "H_UNKNOWN" or h.rejected:
                continue
            for spec in h.checks:
                if len(run.tool_calls) >= max_tool_calls:
                    return
                # avoid duplicate check
                if any((h.hypothesis_id, r.check_type, json.dumps(r.time_range, sort_keys=True, default=str), r.query) == (h.hypothesis_id, spec.check_type, json.dumps(r.time_range, sort_keys=True, default=str), r.query) and json.dumps(spec.params, sort_keys=True, default=str) in r.query + json.dumps(r.value, default=str) for r in results_by_h.get(h.hypothesis_id, [])):
                    pass
                res, evs = await self.registry.run(h.hypothesis_id, spec, ctx)
                # Bind weight by name from scoring config when result is not unavailable
                if res.status != CheckResultStatus.UNAVAILABLE:
                    # registry sets weight_value; but ensure weight_name exists in config; keep as-is.
                    pass
                else:
                    res.weight_value = 0.0
                for ev in evs:
                    await add_evidence(ev)
                results_by_h.setdefault(h.hypothesis_id, []).append(res)
                # attach evidence IDs to hypothesis for reporting
                for eid in res.evidence_ids:
                    if eid not in h.evidence_ids:
                        h.evidence_ids.append(eid)
                run.decision_trace.append({"step": "check", "hypothesis_id": h.hypothesis_id, "check_type": spec.check_type, "status": res.status.value, "summary": res.summary, "evidence_ids": res.evidence_ids, "source_kind": res.source_kind, "weight_name": res.weight_name, "weight_value": res.weight_value})

    async def _refine(self, hypotheses: list[Hypothesis], results_by_h: dict[str, list], evidence: list[EvidenceItem], snapshot: dict[str, Any], run: IncidentRun) -> list[Hypothesis]:
        provider = get_provider(self.settings.llm_provider, self.settings.llm_model, self.settings.anthropic_api_key)
        admin_docs = self._admin_docs(
            [h.component for h in hypotheses] + [e.summary for e in evidence[-10:]]
        )
        client = LLMClient(provider, str(self.settings.prompts_dir), self.llm_cfg.get("prompt_versions", {}),
                           max_tokens=self.settings.llm_max_tokens, temperature=self.settings.llm_temperature,
                           architecture=self.architecture, admin_docs=admin_docs)
        context = json.dumps({
            "hypotheses": [h.model_dump() for h in hypotheses],
            "results": {k: [r.model_dump() for r in v] for k, v in results_by_h.items()},
            "evidence_summaries": [{"evidence_id": e.evidence_id, "kind": e.kind, "summary": e.summary} for e in evidence[-30:]],
            "allowed_failure_domains": self.domains_cfg.get("domains", []),
            "allowed_check_types": self.registry.allowed_types(),
            "topology_nodes": self.topology.nodes()[:60],
        }, default=str)[:12000]
        try:
            parsed, rec, _ = await client.refine(context=context)
            run.llm_calls.append(rec)
            await self.store.append_audit(ts=rec.timestamp.isoformat(), kind="llm_call", incident_id=run.incident_id, run_id=run.run_id, payload=rec.model_dump())
        except Exception as e:
            run.llm_calls.append(LLMCallRecord(call_id=f"llm_ref_err_{uuid.uuid4().hex[:8]}", purpose="refine_hypotheses", provider=provider.name, model=self.settings.llm_model,
                                               prompt_version=self.llm_cfg.get("prompt_versions",{}).get("refine_hypotheses","v1"), prompt_hash="error",
                                               temperature=self.settings.llm_temperature, max_tokens=self.settings.llm_max_tokens, status="error", error=f"{type(e).__name__}: {e}"))
            return hypotheses

        # apply rejections
        rej = {r.hypothesis_id: r.reason for r in parsed.reject}
        for h in hypotheses:
            if h.hypothesis_id in rej:
                h.rejected = True
                h.rejection_reason = rej[h.hypothesis_id]
        # add checks
        by_id = {h.hypothesis_id: h for h in hypotheses}
        for ac in parsed.add_checks:
            h = by_id.get(ac.hypothesis_id)
            if h and ac.check.check_type in self.registry.allowed_types():
                if len(h.checks) < 4 and not any(c.check_type == ac.check.check_type and c.params == ac.check.params for c in h.checks):
                    h.checks.append(ac.check)
        # add hypotheses
        for nh in parsed.add_hypotheses[:2]:
            if len(hypotheses) >= 6:
                break
            cand = Hypothesis(hypothesis_id=nh.hypothesis_id, component=nh.component, failure_domain=nh.failure_domain, mechanism=nh.mechanism,
                              causal_chain=nh.causal_chain, disconfirming_check=nh.disconfirming_check, checks=nh.checks, source="llm")
            validated = self._validate_hypotheses([cand], snapshot)
            if validated:
                hypotheses.append(validated[0])
        run.decision_trace.append({"step": "refine", "missing_evidence": parsed.missing_evidence, "rejected": [r.model_dump() for r in parsed.reject], "added_checks": len(parsed.add_checks), "added_hypotheses": len(parsed.add_hypotheses)})
        return hypotheses

    def _should_propose_fix(self, report: DiagnosisReport) -> bool:
        """Only propose a fix for a strong, real diagnosis with cited evidence."""
        if report.status != DiagnosisStatus.DIAGNOSED or report.verdict != Verdict.REAL:
            return False
        top = next((h for h in report.hypotheses if h.hypothesis_id == report.top_hypothesis_id), None)
        if not top or top.hypothesis_id == "H_UNKNOWN":
            return False
        if report.confidence < 0.45:
            return False
        return bool(cited_evidence_ids(report))

    async def _propose_fix(self, report: DiagnosisReport, run: IncidentRun) -> FixProposal | None:
        """Ask the LLM for a fix, with one retry, then validate strictly.

        Returns a validated FixProposal, or None (falling back to the
        deterministic revert builder) on any failure or invalidity.
        """
        top = next((h for h in report.hypotheses if h.hypothesis_id == report.top_hypothesis_id), None)
        if not top:
            return None
        max_llm_calls = int(self.scoring_cfg.get("limits", {}).get("max_llm_calls", 8))
        if len(run.llm_calls) >= max_llm_calls:
            run.llm_fallback = True
            run.llm_fallback_reason = "LLM call limit reached before fix proposal"
            logger.warning("AI fix proposal skipped: %s", run.llm_fallback_reason)
            return None

        provider = get_provider(self.settings.llm_provider, self.settings.llm_model, self.settings.anthropic_api_key)
        admin_docs = self._admin_docs(
            [top.component, top.mechanism] + [e.summary for e in report.evidence[-10:]]
        )
        client = LLMClient(provider, str(self.settings.prompts_dir), self.llm_cfg.get("prompt_versions", {}),
                           max_tokens=self.settings.llm_max_tokens, temperature=self.settings.llm_temperature,
                           architecture=self.architecture, admin_docs=admin_docs)
        context = self._fix_llm_context(report, top)
        declared = declared_targets_from_topology(self.topology)
        protected = protected_areas_from_architecture(self.architecture)
        report_evidence_ids = {e.evidence_id for e in report.evidence}

        last_error = ""
        for attempt in range(1, 3):
            try:
                proposal, rec, _raw = await client.propose_fix(context=context)
                run.llm_calls.append(rec)
                await self.store.append_audit(ts=rec.timestamp.isoformat(), kind="llm_call",
                                              incident_id=run.incident_id, run_id=run.run_id, payload=rec.model_dump())
                problems = validate_fix_proposal(
                    proposal,
                    report_evidence_ids=report_evidence_ids,
                    declared_targets=declared,
                    protected_areas=protected,
                )
                if not problems:
                    return proposal
                last_error = "invalid proposal: " + "; ".join(problems)
            except Exception as e:
                last_error = f"{type(e).__name__}: {e}"
            logger.warning("AI fix proposal attempt=%d/2 failed: %s", attempt, last_error)
            if attempt == 2:
                break

        reason = redact_text(last_error)[:300] if last_error else "fix proposal invalid"
        run.llm_fallback = True
        run.llm_fallback_reason = reason
        logger.warning("AI fix proposal failed; using deterministic revert builder: %s", reason)
        run.llm_calls.append(LLMCallRecord(call_id=f"llm_fix_err_{uuid.uuid4().hex[:8]}", purpose="propose_fix",
                                           provider=provider.name, model=self.settings.llm_model,
                                           prompt_version=self.llm_cfg.get("prompt_versions", {}).get("propose_fix", "v1"),
                                           prompt_hash="error", temperature=self.settings.llm_temperature,
                                           max_tokens=self.settings.llm_max_tokens, status="error", error=reason))
        await self.store.append_audit(ts=datetime.now(UTC).isoformat(), kind="llm_call",
                                      incident_id=run.incident_id, run_id=run.run_id,
                                      payload={"purpose": "propose_fix", "status": "error", "error": reason})
        return None

    def _fix_llm_context(self, report: DiagnosisReport, top: Hypothesis) -> str:
        causal = [{"cause": link.cause, "effect": link.effect, "mechanism": link.mechanism, "evidence_ids": link.evidence_ids}
                  for link in report.causal_chain]
        return json.dumps({
            "incident": {"incident_id": report.incident_id, "title": report.title, "symptom_summary": report.symptom_summary},
            "top_hypothesis": {
                "hypothesis_id": top.hypothesis_id,
                "component": top.component,
                "failure_domain": top.failure_domain.value,
                "mechanism": top.mechanism,
                "causal_chain": top.causal_chain,
                "disconfirming_check": top.disconfirming_check,
                "checks": [c.model_dump() for c in top.checks],
                "evidence_ids": top.evidence_ids,
            },
            "causal_chain": causal,
            "evidence": [{"evidence_id": e.evidence_id, "kind": e.kind, "summary": e.summary} for e in report.evidence],
            "allowed_change_types": ["code_revert", "config_change", "manual_step", "investigation"],
            "topology_nodes": self.topology.nodes()[:60],
            "declared_services": list(self.topology.services.keys()),
            "declared_datasets": list(self.topology.datasets.keys()),
        }, default=str)[:12000]

    def _missing_evidence(self, ranked: list[Hypothesis], results_by_h: dict[str, list]) -> list[str]:
        missing = []
        top = ranked[0] if ranked else None
        if not top or top.hypothesis_id == "H_UNKNOWN":
            missing.append("No hypothesis had sufficient supporting evidence from independent sources.")
        # generic gaps
        seen_sources = set()
        for h in ranked[:2]:
            for r in results_by_h.get(h.hypothesis_id, []):
                if r.status != CheckResultStatus.UNAVAILABLE:
                    seen_sources.add(r.source_kind)
        for src in ["metrics", "logs", "changes", "data", "topology"]:
            if src not in seen_sources:
                missing.append(f"No usable {src} evidence collected.")
        # unavailable checks
        for h in ranked[:2]:
            for r in results_by_h.get(h.hypothesis_id, []):
                if r.status == CheckResultStatus.UNAVAILABLE:
                    missing.append(f"Check unavailable: {r.check_type} ({r.summary})")
        # de-dup
        out = []
        for m in missing:
            if m not in out:
                out.append(m)
        return out[:15]

    async def _build_report(self, inc: Incident, run: IncidentRun, detection: DetectionResult, ranked: list[Hypothesis], score_expl: dict[str, Any],
                      evidence: list[EvidenceItem], *, inconclusive: bool, status: DiagnosisStatus, missing: list[str]) -> DiagnosisReport:
        top = ranked[0] if ranked else None
        # On abstention, explicitly promote the fixed-score UNKNOWN hypothesis to top
        # so the report never presents an unverified root cause as its conclusion.
        if inconclusive and top and top.hypothesis_id != "H_UNKNOWN":
            unknown_h = next((h for h in ranked if h.hypothesis_id == "H_UNKNOWN"), None)
            if unknown_h is not None:
                top = unknown_h
        rejected = []
        for h in ranked:
            if h.rejected:
                rejected.append({"hypothesis_id": h.hypothesis_id, "component": h.component, "mechanism": h.mechanism, "reason": h.rejection_reason})
            elif top and h.hypothesis_id != top.hypothesis_id and h.hypothesis_id != "H_UNKNOWN":
                rejected.append({
                    "hypothesis_id": h.hypothesis_id,
                    "component": h.component,
                    "mechanism": h.mechanism,
                    "score": h.score,
                    "confidence": h.confidence,
                    "reason": "Did not meet diagnosis threshold (inconclusive)" if inconclusive else "Lower evidence score than top hypothesis",
                })

        # timeline
        timeline = []
        for a in sorted(inc.alerts, key=lambda x: (x.starts_at or x.received_at)):
            timeline.append(TimelineEvent(timestamp=a.starts_at or a.received_at, source="alert", event=f"Alert {a.status}: {a.labels.get('alertname','unknown')}", evidence_ids=[]))
        # changes from evidence
        for ev in evidence:
            if ev.kind in {"change_correlation"} and isinstance(ev.value, dict):
                for item in (ev.value.get("items") or [])[:5]:
                    ts = _parse_dt(item.get("timestamp"))
                    timeline.append(TimelineEvent(timestamp=ts, source="change", event=f"Change: {item.get('component')} {item.get('summary')}", evidence_ids=[ev.evidence_id]))
        # sort timeline
        timeline = sorted([t for t in timeline if t.timestamp is not None], key=lambda t: t.timestamp)[:30]

        causal_chain = []
        if top and top.hypothesis_id != "H_UNKNOWN" and not inconclusive:
            chain = top.causal_chain or [top.component, top.mechanism, inc.symptom_summary]
            for i in range(len(chain) - 1):
                causal_chain.append(CausalLink(cause=chain[i], effect=chain[i+1], mechanism=top.mechanism, evidence_ids=top.evidence_ids[:5], confidence_note="Supported by scored evidence; see evidence IDs."))

        confidence = top.confidence if top else 0.0
        if inconclusive and top and top.hypothesis_id != "H_UNKNOWN":
            # keep confidence but mark inconclusive
            pass
        report = DiagnosisReport(
            incident_id=inc.incident_id,
            status=status,
            verdict=detection.verdict,
            severity=detection.severity,
            failure_domains=detection.failure_domains,
            title=inc.title,
            symptom_summary=inc.symptom_summary,
            timeline=timeline,
            hypotheses=ranked,
            top_hypothesis_id=(top.hypothesis_id if top else None),
            confidence=confidence,
            confidence_label="uncalibrated evidence score",
            confidence_explanation=_confidence_explanation(score_expl),
            causal_chain=causal_chain,
            evidence=evidence,
            rejected_hypotheses=rejected,
            missing_evidence=missing,
            recommended_next_checks=_recommended_next_checks(missing),
            limits=self.scoring_cfg.get("limits", {}),
            run_metadata={
                "run_id": run.run_id,
                "model": run.model,
                "prompt_versions": run.prompt_versions,
                "sampling": run.sampling,
                "config_versions": run.config_versions,
                "tool_call_count": len(run.tool_calls),
                "llm_call_count": len(run.llm_calls),
                "llm_fallback": run.llm_fallback,
                "llm_fallback_reason": run.llm_fallback_reason,
                "started_at": run.started_at.isoformat(),
                "completed_at": (run.completed_at.isoformat() if run.completed_at else None),
            },
        )
        llm_proposal = await self._propose_fix(report, run) if self._should_propose_fix(report) else None
        remediation, approval = build_remediation(report, self.topology, llm_proposal=llm_proposal)
        report.remediation = remediation
        report.approval_package = approval
        return report

    async def _finalize(self, inc: Incident, run: IncidentRun, report: DiagnosisReport, failed: bool = False) -> None:
        run.status = "failed" if failed else "completed"
        run.completed_at = datetime.now(UTC)
        await self.store.save_run(json.loads(run.model_dump_json()))
        inc.state = IncidentState.DIAGNOSED
        inc.updated_at = datetime.now(UTC)
        await self.store.upsert_incident(json.loads(inc.model_dump_json()))
        # save report files
        self._write_report_files(report, run)
        await self.store.append_audit(ts=datetime.now(UTC).isoformat(), kind="diagnosis_completed", incident_id=inc.incident_id, run_id=run.run_id,
                                      payload={"status": report.status.value, "top_hypothesis_id": report.top_hypothesis_id, "confidence": report.confidence})

    def _write_report_files(self, report: DiagnosisReport, run: IncidentRun) -> None:
        out = self.settings.reports_dir
        out.mkdir(parents=True, exist_ok=True)
        base = out / report.incident_id
        base.mkdir(parents=True, exist_ok=True)
        # Redact secret-looking values before anything is persisted.
        report_dict = redact_obj(json.loads(report.model_dump_json()))
        run_dict = redact_obj(json.loads(run.model_dump_json()))
        (base / "report.json").write_text(json.dumps(report_dict, indent=2), encoding="utf-8")
        (base / "trace.json").write_text(json.dumps({
            "run": run_dict, "decision_trace": run.decision_trace,
            "tool_calls": [redact_obj(t.model_dump()) for t in run.tool_calls],
            "llm_calls": [redact_obj(c.model_dump()) for c in run.llm_calls],
        }, default=str, indent=2), encoding="utf-8")
        (base / "report.md").write_text(_render_markdown(report), encoding="utf-8")
        (base / "report.html").write_text(_render_html(report), encoding="utf-8")
        if report.remediation and report.approval_package:
            approval_dict = redact_obj(json.loads(report.approval_package.model_dump_json()))
            (base / "approval_package.json").write_text(json.dumps(approval_dict, indent=2), encoding="utf-8")
            (base / "approval_package.md").write_text(_render_approval_markdown(report), encoding="utf-8")


def _fingerprint(alert: dict[str, Any]) -> str:
    labels = alert.get("labels") or {}
    raw = json.dumps(labels, sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _parse_dt(value: Any):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        s = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except Exception:
        return None


def _confidence_explanation(score_expl: dict[str, Any]) -> str:
    if not score_expl:
        return "No scoring explanation available."
    top = score_expl.get("top_hypothesis_id")
    margin = score_expl.get("margin_over_unknown")
    inconclusive = score_expl.get("inconclusive")
    return f"Top={top}, margin_over_unknown={margin}, inconclusive={inconclusive}. Score is a deterministic weighted sum over independent evidence sources; confidence is softmax over hypotheses including UNKNOWN."


def _recommended_next_checks(missing: list[str]) -> list[str]:
    out = []
    for m in missing[:5]:
        out.append(f"Collect read-only evidence for: {m}")
    if not out:
        out.append("No additional checks recommended.")
    return out


def _render_markdown(report: DiagnosisReport) -> str:
    lines = []
    lines.append(f"# Incident diagnosis: {report.title}")
    lines.append("")
    lines.append(f"- Incident ID: `{report.incident_id}`")
    lines.append(f"- Status: **{report.status.value}**")
    lines.append(f"- Verdict: **{report.verdict.value}**")
    lines.append(f"- Severity: **{report.severity.value}**")
    lines.append(f"- Domains: {', '.join(d.value for d in report.failure_domains)}")
    lines.append(f"- Confidence: **{report.confidence:.2f}** ({report.confidence_label})")
    lines.append(f"- Top hypothesis: `{report.top_hypothesis_id}`")
    if report.approval_package:
        lines.append(f"- Approval status: **{report.approval_package.status.value}**")
    if (report.run_metadata or {}).get("llm_fallback"):
        reason = (report.run_metadata or {}).get("llm_fallback_reason") or "no live AI response"
        lines.append(f"- **Rule-based fallback used (no live AI diagnosis)**: {reason}")
    lines.append("")
    lines.append("## Symptom")
    lines.append(report.symptom_summary or "(none)")
    lines.append("")
    lines.append("## Diagnosis")
    top = next((h for h in report.hypotheses if h.hypothesis_id == report.top_hypothesis_id), None)
    if top:
        lines.append(f"- Likely cause: {top.mechanism}")
        lines.append(f"- Affected component: `{top.component}`")
        lines.append(f"- Domain: `{top.failure_domain.value}`")
        lines.append(f"- Score: {top.score:.3f}, confidence: {top.confidence:.3f}")
        lines.append(f"- Causal chain: {' -> '.join(top.causal_chain) if top.causal_chain else '(none)'}")
    else:
        lines.append("- No top hypothesis.")
    lines.append("")
    lines.append("## Confidence explanation")
    lines.append(report.confidence_explanation)
    lines.append("")
    lines.append("## Recommendation")
    rec = report.remediation
    if rec:
        lines.append(f"- Kind: **{rec.kind.value}**")
        lines.append(f"- Summary: {rec.summary}")
        for i, ch in enumerate(rec.proposed_changes, start=1):
            lines.append(f"- Proposed change {i}: {ch.summary}")
            lines.append(f"  - Target: `{ch.target}`")
            lines.append(f"  - Type: {ch.change_type}")
            if ch.steps:
                lines.append("  - Steps:")
                for s in ch.steps:
                    lines.append(f"    - {s}")
            if ch.diff:
                lines.append("  - Diff:")
                lines.append("```diff")
                lines.append(ch.diff)
                lines.append("```")
            if ch.evidence_ids:
                lines.append(f"  - Evidence: {', '.join(ch.evidence_ids)}")
        lines.append("")
        lines.append("### Risks")
        for r in rec.risks or ["Unknown."]:
            lines.append(f"- {r}")
        lines.append("")
        lines.append("### Impact")
        lines.append(f"- Affected pipelines: {', '.join(rec.impact.affected_pipelines) or 'Unknown'}")
        lines.append(f"- Affected models: {', '.join(rec.impact.affected_models) or 'Unknown'}")
        lines.append(f"- Downstream users: {', '.join(rec.impact.downstream_users) or 'Unknown'}")
        lines.append(f"- If no action is taken: {rec.impact.impact_if_no_action}")
        for u in rec.impact.unknowns:
            lines.append(f"- Unknown: {u}")
        lines.append("")
        lines.append("### Validation")
        lines.append("- Before apply:")
        for v in rec.validation.before_apply or ["Unknown."]:
            lines.append(f"  - {v}")
        lines.append("- After apply:")
        for v in rec.validation.after_apply or ["Unknown."]:
            lines.append(f"  - {v}")
        lines.append("- Success criteria:")
        for v in rec.validation.success_criteria or ["Unknown."]:
            lines.append(f"  - {v}")
        for u in rec.validation.unknowns:
            lines.append(f"- Unknown: {u}")
        lines.append("")
        lines.append("### Rollback")
        for v in rec.rollback.steps or ["Unknown."]:
            lines.append(f"- {v}")
        for r in rec.rollback.irreversible_risks:
            lines.append(f"- Irreversible risk: {r}")
        for u in rec.rollback.unknowns:
            lines.append(f"- Unknown: {u}")
    else:
        lines.append("- No recommendation available.")
    lines.append("")
    lines.append("## Approval package")
    ap = report.approval_package
    if ap:
        lines.append(f"- Status: **{ap.status.value}**")
        lines.append(f"- Action requested: {ap.action_requested}")
        lines.append(f"- Diagnosis summary: {ap.diagnosis_summary}")
        lines.append(f"- Proposed fix summary: {ap.proposed_fix_summary}")
        lines.append(f"- Impact summary: {ap.impact_summary}")
        lines.append(f"- Validation summary: {ap.validation_summary}")
        lines.append(f"- Rollback summary: {ap.rollback_summary}")
        lines.append(f"- Evidence IDs: {', '.join(ap.evidence_ids) or 'None'}")
        for u in ap.unknowns:
            lines.append(f"- Unknown: {u}")
        lines.append(f"- Note: {ap.export_note}")
    else:
        lines.append("- No approval package available.")
    lines.append("")
    lines.append("## Timeline")
    for t in report.timeline:
        ts = t.timestamp.isoformat() if t.timestamp else "?"
        lines.append(f"- `{ts}` [{t.source}] {t.event} (evidence: {', '.join(t.evidence_ids) or 'n/a'})")
    if not report.timeline:
        lines.append("- No timeline events available.")
    lines.append("")
    lines.append("## Causal chain")
    for link in report.causal_chain:
        lines.append(f"- {link.cause} -> {link.effect} | mechanism: {link.mechanism} | evidence: {', '.join(link.evidence_ids) or 'n/a'}")
    if not report.causal_chain:
        lines.append("- No causal chain produced (inconclusive or insufficient evidence).")
    lines.append("")
    lines.append("## Evidence")
    for ev in report.evidence:
        lines.append(f"- `{ev.evidence_id}` [{ev.source}/{ev.kind}] {ev.summary}")
        lines.append(f"  - query: `{ev.query}`")
        if ev.time_range:
            lines.append(f"  - time_range: `{json.dumps(ev.time_range, default=str)}`")
    if not report.evidence:
        lines.append("- No evidence collected.")
    lines.append("")
    lines.append("## Rejected / lower-ranked hypotheses")
    for h in report.rejected_hypotheses:
        lines.append(f"- `{h.get('hypothesis_id')}` {h.get('component','')}: {h.get('reason','')}")
    if not report.rejected_hypotheses:
        lines.append("- None.")
    lines.append("")
    lines.append("## Missing evidence / next read-only checks")
    for m in report.missing_evidence:
        lines.append(f"- {m}")
    if not report.missing_evidence:
        lines.append("- None identified.")
    lines.append("")
    lines.append("## Run metadata")
    lines.append("```json")
    lines.append(json.dumps(report.run_metadata, indent=2, default=str))
    lines.append("```")
    return "\n".join(lines) + "\n"


def _render_approval_markdown(report: DiagnosisReport) -> str:
    ap = report.approval_package
    rec = report.remediation
    lines = ["# Approval package", ""]
    lines.append(f"- Incident: `{report.incident_id}`")
    lines.append(f"- Approval status: **{ap.status.value}**")
    lines.append(f"- Action requested: {ap.action_requested}")
    lines.append(f"- Recommendation: {rec.kind.value} — {rec.summary}")
    lines.append("")
    lines.append("## Diagnosis")
    lines.append(ap.diagnosis_summary)
    lines.append("")
    lines.append("## Proposed fix")
    lines.append(ap.proposed_fix_summary)
    for ch in rec.proposed_changes:
        if ch.diff:
            lines.append("")
            lines.append("Proposed patch (review required; NOT applied):")
            lines.append("")
            lines.append("```diff")
            lines.append(ch.diff)
            lines.append("```")
        if ch.steps:
            lines.append("")
            lines.append("Steps:")
            for step in ch.steps:
                lines.append(f"- {step}")
    lines.append("")
    lines.append("## Evidence")
    for eid in ap.evidence_ids:
        lines.append(f"- `{eid}`")
    if not ap.evidence_ids:
        lines.append("- None cited")
    lines.append("")
    lines.append("## Risks")
    for risk in ap.risks or ["Unknown."]:
        lines.append(f"- {risk}")
    lines.append("")
    lines.append("## Impact")
    lines.append(ap.impact_summary)
    lines.append("")
    lines.append("## Validation")
    lines.append(ap.validation_summary)
    lines.append("")
    lines.append("## Rollback")
    lines.append(ap.rollback_summary)
    lines.append("")
    lines.append("## Unknowns")
    for u in ap.unknowns or ["None listed."]:
        lines.append(f"- {u}")
    lines.append("")
    lines.append(f"> {ap.export_note}")
    return "\n".join(lines) + "\n"


def _render_html(report: DiagnosisReport) -> str:
    # minimal standalone HTML
    import html
    md = _render_markdown(report)
    escaped = html.escape(md)
    return f"""<!doctype html>
<html><head><meta charset='utf-8'><title>Incident {html.escape(report.incident_id)}</title>
<style>body{{font-family:system-ui,Arial,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;line-height:1.4}} pre{{white-space:pre-wrap;background:#f6f8fa;padding:1rem;border-radius:8px}} .meta{{color:#444}}</style>
</head><body>
<h1>Incident Diagnosis Report</h1>
<p class='meta'>Schema v{html.escape(report.schema_version)} | {html.escape(report.status.value)} | confidence {report.confidence:.2f} ({html.escape(report.confidence_label)})</p>
<pre>{escaped}</pre>
</body></html>"""
