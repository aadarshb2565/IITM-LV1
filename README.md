# Incident Intelligence (Level 1)

A read-only, agentic **Incident Intelligence** framework for a data platform. It detects incidents, investigates using a dependency/lineage graph, tests falsifiable hypotheses with real tool calls, and produces an evidence-backed diagnosis report with a deterministic confidence score.

> **Advisor only.** The agent never changes code, configuration, or infrastructure. It has no Docker socket, no shell/SSH, and no write credentials.

## What makes this different

1. **Hypotheses over a graph, not free-form log chat.** The investigator builds a time-bounded snapshot around the symptom’s neighborhood in a dependency/lineage graph (`config/topology.yaml`), then proposes and tests hypotheses.
2. **Deterministic confidence.** Code computes confidence from check outcomes (`SUPPORTS`/`REFUTES`/`UNAVAILABLE`) using versioned weights in `config/scoring.yaml`. The LLM cannot set confidence.
3. **Can answer INCONCLUSIVE.** If evidence is weak/conflicting, the top hypothesis loses to `UNKNOWN`, or confidence is below threshold, the report says `INCONCLUSIVE` and lists missing evidence.
4. **Benchmarked against baselines.** The evaluation harness compares the full agent to simpler baselines (logs-in-prompt, retrieval+one-prompt) on injected faults (see `evaluation/`).

This is intentionally different from “LLM + observability query chat” (e.g. log summarizers). The LLM proposes hypotheses/check parameters; code executes checks and scores evidence.

## Architecture

```mermaid
flowchart LR
  subgraph Platform[Demo Data Platform - platform network]
    SA[Source API] --> LZ[Landing Zone\nfake-gcs-server]
    LZ --> RAW[(Postgres raw)]
    RAW --> DBT[dbt models]
    DBT --> MART[(Postgres marts)]
    MART --> SERV[Serving API]
    AF[Airflow] --> SA
    AF --> DBT
    PROM[Prometheus] --> AM[Alertmanager]
    LOKI[Loki]
    ALLOY[Alloy] --> LOKI
    CL[Change Log]
  end

  AM -->|webhook| INV[Investigator\nread-only advisor]
  subgraph Isolated[investigator_net - internal]
    INV --> GW[Gateway\nallowlisted read-only APIs]
  end
  GW --> PROM
  GW --> LOKI
  GW --> AF
  GW --> CL
  GW --> WR[Warehouse Reader\nread-only templates]
  GW --> LZ
  WR -->|read-only SQL| RAW
  WR --> MART
  INV --> STORE[(Incident Store\nSQLite)]
  INV --> REP[Reports + Traces]
```

## How it works (Level 1 pipeline)

Plain Python state machine:

1. **Intake** – dedupe Alertmanager alerts, group repeats, open one incident, handle resolved notices.
2. **Detect** – verdict `REAL`/`FALSE_ALARM`/`UNCERTAIN`, multi-label failure domain, severity (rules), evidence.
3. **Triage** – walk dependency/lineage graph from symptom; collect time-bounded snapshot (metrics, logs, task runs, schema, data stats/freshness, recent changes).
4. **Hypothesise** – LLM proposes 3-6 candidates (component, mechanism, domain, causal chain, typed checks, disconfirming check). Data is delimited as untrusted.
5. **Test** – code runs typed read-only checks. Each returns `SUPPORTS`/`REFUTES`/`UNAVAILABLE` with query/time range/value/evidence ID.
6. **Refine** – bounded LLM refinement (more checks/rejections) within limits.
7. **Diagnose** – deterministic scoring + timeline + causal chain + report. Can return `INCONCLUSIVE`.

## Confidence

`score(h) = prior(h) + Σ_sources strongest_support + Σ_sources strongest_refute` (independent source buckets: metrics/logs/changes/data/topology/timing). Confidence is softmax over hypotheses including `UNKNOWN`. 

Guardrails (configurable in `config/scoring.yaml`):
- cap at 0.5 when <2 independent sources support top hypothesis
- `INCONCLUSIVE` if UNKNOWN wins, score/margin too low, or confidence below threshold

Reports label this as **“uncalibrated evidence score”** until calibrated on benchmark runs.

## Read-only enforcement

- Investigator runs on an **internal** Docker network (`investigator_net`), no public ports except the local UI bind.
- No Docker socket, no shell/SSH, no system credentials mounted.
- Investigator talks only to `gateway` (allowlisted endpoints). Gateway holds platform credentials.
- Warehouse access goes through `warehouse-reader` with a **read-only Postgres role**, parameterized templates, `BEGIN READ ONLY`, statement timeout, row limit, and PII/secret masking.
- Pipeline repo is mounted read-only.
- Investigator writes only to its own SQLite incident store and report volume.
- LLM calls (when enabled) are routed through gateway; investigator does not need direct internet/API key.
- Every tool/LLM call is audited.

## Quickstart

Prereqs: Docker + Docker Compose + make. (Host Python not required.)

```bash
cp .env.example .env
make demo
```

### LLM configuration (optional)

Default is **no API key** (`LLM_PROVIDER=mock`). The investigator still runs real checks and deterministic scoring; the trace records mock/fallback LLM use.

To use a real model, set these in `.env` (credentials are used by `gateway`, not exposed to the investigator):

- **OpenAI:** `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-4o-mini` (or another allowed model), `OPENAI_API_KEY=...`
- **Gemini:** `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-1.5-flash`, `GEMINI_API_KEY=...`
- **Ollama (local, no key):** `LLM_PROVIDER=ollama`, `LLM_MODEL=llama3.1:8b`, `OLLAMA_BASE_URL=http://host.docker.internal:11434` (or your Ollama host). Ensure Ollama is running and the model is pulled.
- **Anthropic (optional):** `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-sonnet-4-5`, `ANTHROPIC_API_KEY=...`

Optional safety knobs: `ALLOWED_LLM_PROVIDERS`, `ALLOWED_LLM_MODELS` (comma-separated).

Then open:
- Investigator UI: http://localhost:8088/
- Prometheus: http://localhost:9090/
- Alertmanager: http://localhost:9093/
- Grafana: http://localhost:3000/ (admin/admin)
- Airflow: http://localhost:8080/ (admin/admin)

### Inject a fault

```bash
make inject SCENARIO=dbt_sql_error
# wait for alert + investigation, then refresh UI
```

Available scenarios:

```bash
docker compose --profile tools run --rm injector python -m injector.cli list
```

Scenarios include: pipeline failure/staleness, schema/contract drift, SQL/dbt error, source API outage, bad source data, warehouse lock/contention, storage unavailability (local GCP-like simulation), two false alarms, one red-herring case, and one ambiguous `INCONCLUSIVE` case.

### Reset

```bash
make reset
```

## Demo walkthrough

See [`docs/DEMO.md`](docs/DEMO.md). For a no-API-key demo, leave `ANTHROPIC_API_KEY` empty: the investigator uses a deterministic fallback hypothesis proposer and still runs real checks/scoring (trace labels fallback).

## Diagnosis report

Each incident produces:
- `reports/out/<incident_id>/report.json` (schema-validated, versioned)
- `reports/out/<incident_id>/report.md`
- `reports/out/<incident_id>/report.html`
- `reports/out/<incident_id>/trace.json` (hypotheses, tool calls, results, score changes, decisions)

UI shows verdict, severity, domain, timeline, causal chain, confidence, evidence (exact queries), rejected hypotheses, and gaps.

## Add a connector / check / scenario

### New check
1. Add a class in `services/investigator/investigator/checks/` implementing `check_type`, `source_kind`, and `run(...)`.
2. Register it in `checks/registry.py`.
3. Add weight mapping in `config/scoring.yaml` if needed.
4. Add unit test.

### New connector / data source
1. Add an allowlisted read-only endpoint in `services/gateway/gateway/main.py`.
2. Add a client method in `investigator/connectors/gateway_client.py`.
3. Use it from a check; never give investigator direct credentials.

### New scenario
1. Add a function in `services/injector/injector/cli.py` and register it in `SCENARIOS`.
2. Ensure it emits realistic changes through change-log where appropriate.
3. Add/extend evaluation scenario mapping in `evaluation/scenarios.yaml`.

## Evaluation

Run:

```bash
make eval
```

This resets baseline, injects scenarios, waits for reports, and compares baselines:
- **A**: logs in one prompt (baseline)
- **B**: retrieval + one prompt (baseline)
- **C**: full agent (graph + typed checks + deterministic scoring)

Metrics reported: detection accuracy, false-alarm rate, domain/component/mechanism accuracy, correct abstention (INCONCLUSIVE), confident-but-wrong rate, calibration buckets, time/cost (when LLM used). Results are written to `reports/eval/`.

*Note:* LLM-dependent baselines require `ANTHROPIC_API_KEY`. The full agent can run in deterministic fallback mode without a key (reported as fallback in trace).

## Tests

```bash
make test        # unit + safety (Dockerized)
make test-e2e    # requires platform running
make lint
```

If Docker tool-image build is unavailable on your host, you can run the local fallback (creates a venv under `/tmp/opencode`):

```bash
make test-local
```

Safety tests verify read-only allowlists, identifier validation, prompt-injection delimiting, redaction, and that investigator code contains no scenario-name hardcoding.

## Limitations

- GCP faults are **simulated locally** (fake-gcs, local failure injection). Real GCP logging/monitoring connectors are not implemented/tested; interfaces are designed so read-only roles can be added.
- Confidence is an **uncalibrated evidence score** unless benchmark calibration is run.
- The deterministic fallback LLM mode is for offline demos; real hypothesis quality depends on configured model.
- Evaluation quality depends on scenario coverage; hidden judge scenarios should be added to the same harness.
- This is Level 1 only: no remediation recommendations, no approval workflow.

## Related work

- HolmesGPT / observability LLM agents: query observability data with LLMs. This project differs by graph-scoped hypothesis testing, deterministic scoring, and explicit INCONCLUSIVE behavior.
- SRE incident copilots/runbook bots: often recommendation-oriented; this system is diagnosis-only and read-only by construction.
- Data observability tools (freshness/quality monitors): provide signals; this system correlates signals + changes + lineage + checks into a causal diagnosis.

## License

No LICENSE file is added by this agent (per instructions). Recommendation: **Apache-2.0**.

Why:
- Permissive and common for platform/agent tooling; compatible with most dependencies used here (FastAPI/MIT, Pydantic/MIT, Prometheus/Apache-2.0, Loki/AGPLv3 is a runtime dependency not linked into source, Airflow/Apache-2.0, dbt-postgres/Apache-2.0).
- Provides explicit patent grant.
- Avoids copyleft obligations for downstream users.

Before publishing, check dependency/image licenses and flag AGPL components (Grafana/Loki images are AGPLv3; they are used as unmodified containers). See `THIRD_PARTY.md`.
