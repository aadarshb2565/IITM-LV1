# Design (Level 1)

## 1. Architecture

This project implements a read-only Incident Intelligence agent for a demo data platform. The agent is an **advisor**: it detects, investigates, and diagnoses incidents with evidence and confidence; it never mutates code, config, or infrastructure.

### Components

- **Demo data platform (Docker Compose)**
  - `source-api`: mock upstream API (orders/customers) with controllable fault modes.
  - `fake-gcs-server`: local object-storage landing zone (GCP-like simulation).
  - `postgres`: warehouse (`raw`, `staging`, `marts`, `ops` schemas).
  - `airflow-*`: orchestrates ingestion + dbt run (`daily_pipeline`).
  - `dbt`: transforms raw -> staging -> marts.
  - `serving-api`: reads marts for downstream impact simulation.
  - `prometheus` + `alertmanager` + exporters + `metrics-exporter`: metrics/alerts.
  - `loki` + `alloy`: logs.
  - `grafana`: observability UI.
  - `change-log`: append-only change/deploy/config event store (simulated deploy/git metadata).
  - `toxiproxy`: local fault injection for dependency/network simulation.

- **Investigator (advisor)**
  - FastAPI service (`investigator`) receives Alertmanager webhooks.
  - Plain Python state machine pipeline: **Intake -> Detect -> Triage -> Hypothesise -> Test -> Refine -> Diagnose**.
  - Stores incidents/runs/audit/evidence in its own SQLite DB (`/data/incidents.db`).
  - Writes versioned diagnosis reports (`report.json`, `report.md`, `report.html`) and reasoning traces (`trace.json`).

- **Read-only enforcement boundary**
  - `gateway`: allowlisted read-only API facade. Holds credentials for Prometheus/Loki/Airflow/warehouse-reader/change-log/storage listing and optional LLM API key. Investigator can only call gateway endpoints.
  - `warehouse-reader`: read-only DB role, parameterized SQL templates only, `BEGIN READ ONLY` + statement timeout + row limits + masking.
  - Pipeline repo mounted read-only into investigator.

### Network isolation

- `investigator_net` is an **internal** Docker network. Investigator is attached only to this network.
- Gateway/warehouse-reader bridge `investigator_net` and `platform` network.
- Investigator has no Docker socket mount, no shell/SSH tools, no host credentials, and no direct DB credentials.

## 2. Detection, investigation, diagnosis

### Signals / intake
Alertmanager posts alerts to investigator webhook. Pipeline/task/freshness/data-quality issues are surfaced as Prometheus alerts (same path). Intake deduplicates by a deterministic dedupe key (alertname/service/table/dag context) and groups repeats into one incident. Resolved notices close the incident state.

### Detect
Detect computes a verdict (`REAL`, `FALSE_ALARM`, `UNCERTAIN`) with evidence (firing/resolved counts, persistence, recent changes). It classifies failure domain (multi-label from configured taxonomy, including `other`) and severity (rules based on downstream impact/domain/symptom). False alarms still produce a short report.

### Triage
Triage uses the dependency/lineage graph (`config/topology.yaml`) to determine neighborhood/blast radius from symptom labels. It takes a time-bounded snapshot via gateway: alerts, metric/log samples, Airflow run history, schema columns, table freshness/stats, and recent change-log entries.

### Hypothesise
The LLM receives only redacted/delimited context and proposes 3-6 structured hypotheses (component, failure domain, mechanism, causal chain, disconfirming check, concrete typed checks). It is instructed to treat observed data as untrusted and never suggest mutations. Output is Pydantic-validated JSON; invalid output falls back to deterministic generic hypotheses.

### Test
Code executes typed checks through the gateway. Generic check primitives include:
- metric baseline deviation (`metric_baseline`)
- log pattern search (`log_pattern`)
- change correlation (`change_correlation`)
- schema diff (`schema_diff`)
- data stats/null/freshness (`data_stats`, `freshness`)
- task run history (`task_run_history`)
- dependency health (`dependency_health`)
- resource saturation (`resource_saturation`)

Each check returns `SUPPORTS`, `REFUTES`, or `UNAVAILABLE` with query/time range/value/evidence IDs. Missing data is never counted as support.

### Refine / diagnose
The LLM may request additional read-only checks or reject hypotheses (bounded by limits in config). Scoring is deterministic code. The report includes timeline, ranked hypotheses, causal chain for top hypothesis, rejected hypotheses, missing evidence, and confidence.

## 3. Confidence scoring (deterministic)

Weights/thresholds are versioned in `config/scoring.yaml`; the LLM cannot set them.

For hypothesis `h`:

`score(h) = prior(h) + Σ_source strongest_support(source,h) + Σ_source strongest_refute(source,h)`

Sources are independent buckets: metrics, logs, changes, data, topology, timing. Within each source, the strongest supporting and strongest refuting evidence are included (refutes are negative). UNKNOWN has fixed score 0.

Confidence is softmax over all hypotheses including UNKNOWN. Guardrails:
- confidence capped at 0.5 when fewer than 2 independent sources support top hypothesis;
- `INCONCLUSIVE` when UNKNOWN wins, or top score < min score, or margin over UNKNOWN too small, or confidence below threshold.

The report labels confidence as **"uncalibrated evidence score"** until calibrated on labeled runs.

## 4. Safety and audit

- Read-only gateway allowlists endpoints, query templates, and parameter shapes.
- Warehouse reader uses read-only transaction, timeout, row limit, identifier validation, and masking.
- LLM calls route through gateway; investigator does not require direct LLM credentials.
- Untrusted data (logs/changes/data) is delimited in prompts and redacted before storage/prompting.
- Every tool call and LLM call is audited to SQLite with args summary, result summary, duration, and errors.
- Tests cover allowlist rejection, identifier rejection, prompt delimiting, redaction, and "no scenario-name hardcoding" in investigator code.

## 5. Limitations

- GCP faults are simulated locally (fake-gcs, local services, toxiproxy); real GCP connectors are interface-level only and not claimed as tested.
- LLM hypothesis quality depends on model/prompt; deterministic scoring prevents the LLM from setting confidence.
- Freshness/quality metrics are exported by a simple polling exporter; production would use native instrumentation.
- No remediation/approval workflow (Level 2).
- Calibration is not claimed without benchmark runs; reports use "uncalibrated evidence score".
- Some checks are generic heuristics (baseline z-score, log pattern count) and may be insufficient for novel failures; inconclusive is an expected outcome.
