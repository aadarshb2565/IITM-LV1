# Incident Intelligence (incident agent for data pipelines)

A read-only, agentic **incident agent for data pipelines**. It detects and diagnoses incidents using a dependency/lineage graph, tests falsifiable hypotheses with real tool calls, and produces an evidence-backed diagnosis report with a deterministic confidence score; it then builds a remediation recommendation (or further-investigation steps) and an exportable approval package, stopping at the human approval gate.

It is currently demonstrated on a simulated Airflow and dbt data platform (`demo/`). The product core is stack-agnostic in principle but is not claimed to work on any stack without installation-specific config (`config/topology.yaml`, `config/architecture.md`, prompts) and connector wiring supplied by the operator.

> **Advisor only — ends at a human approval gate.** The agent never changes code, configuration, or infrastructure. It has no Docker socket, no shell/SSH, no direct credentials, and no endpoint to apply, run, merge, or deploy anything. The agent proposes an exact change for human review and stops at **`Awaiting human approval`**; no changes are applied.

## What makes this different

1. **Hypotheses over a graph, not free-form log chat.** The investigator builds a baseline-bounded snapshot around the symptom's neighbourhood in a dependency/lineage graph (`demo/config/topology.yaml` for the demo; blank example `config/topology.yaml` for a new installation), then proposes and tests hypotheses.
2. **Deterministic confidence.** Code computes confidence from check outcomes (`SUPPORTS`/`REFUTES`/`UNAVAILABLE`) using versioned weights in `config/scoring.yaml` (v2, `softmax_temperature: 0.35`). The LLM cannot set confidence.
3. **Can answer INCONCLUSIVE.** If confidence is below threshold, `UNKNOWN` wins, or the margin/score is too low, the report says `INCONCLUSIVE` and lists missing evidence.
4. **False-alarm detection.** Transient soft-severity alerts with no hard failure signature are classified `FALSE_ALARM` in Detect, before hypothesis scoring.
5. **Evidence-backed remediation, stopped at approval.** When diagnosis is strong, the agent cites the evidence for an exact proposed patch, risks, impact, before/after validation, and rollback; when evidence is weak, it recommends further investigation instead of a fix. The approval package is exportable as Markdown or JSON and always ends at `Awaiting human approval`.
6. **Benchmarked against baselines.** The product `evaluation/` harness compares the full agent to simpler baselines (logs-in-prompt, retrieval+one-prompt) on tuning and held-out injected faults, using demo scenarios from `demo/evaluation/scenarios.yaml`.

This is intentionally different from "LLM + observability query chat". The LLM proposes hypotheses and check parameters; code executes checks and scores evidence.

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
  subgraph Isolated[investigator_net - internal, no masquerade]
    INV -->|only egress| GW[Gateway\nallowlisted read-only APIs]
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
  INV --> REP[Reports + Reasoning Traces]
```

## How it works (incident-agent pipeline)

Plain Python state machine:

1. **Intake** – dedupe Alertmanager alerts by alert/service/table/dag context, group repeats into one incident, handle resolved notices (soft-severity resolutions trigger a final classification).
2. **Detect** – verdict `REAL`/`FALSE_ALARM`/`UNCERTAIN`, multi-label failure domain, severity, live firing-alert and recent-task-failure signals.
3. **Triage** – determine the last generic baseline-reset boundary, walk the dependency/lineage graph from the symptom, and collect a time-bounded snapshot via the gateway (alerts, log samples, Airflow runs, schema columns, freshness/stats, change-log entries). All historical checks are clipped to that boundary so earlier scenarios cannot contaminate evidence.
4. **Hypothesise** – the LLM (or config-driven mock proposer) reads the admin-authored architecture description (`demo/config/architecture.md` for the demo; blank example `config/architecture.md` for a new installation, in the system prompt) plus relevant admin docs and proposes 3–6 structured hypotheses (component, mechanism, domain, causal chain, disconfirming check, typed checks). Retrieved knowledge and observed data are delimited as untrusted; output is Pydantic-validated. The architecture description and all `config/*.yaml` files are validated together at startup with clear errors on any mismatch.
5. **Test** – code runs typed read-only checks. Each returns `SUPPORTS`/`REFUTES`/`UNAVAILABLE` with query, time range, value, and evidence ID.
6. **Refine** – bounded LLM refinement (additional checks/rejections) within configured limits.
7. **Diagnose** – deterministic scoring + timeline + causal chain + report, or explicit `INCONCLUSIVE` with missing evidence.
8. **Recommend** – when diagnosis is supported by cited evidence and an exact fix is available, propose a concrete fix. The LLM (versioned prompt `prompts/propose_fix_v1.txt`) recommends one of four change types: `code_revert` (reverse a correlated commit's diff), `config_change` (a declared config/credential location, never a protected area), `manual_step` (numbered human instructions, no automated patch, flagged when it touches a protected area such as credential rotation), or `investigation` (no fix, further read-only steps only). Every proposal is strictly validated before reaching the report — targets must be declared in `config/topology.yaml`/`config/architecture.md`, cited evidence must exist, diffs must be valid unified diffs, and diffs may never touch protected areas. Invalid proposals or failed calls fall back to the deterministic revert builder with the fallback disclosed. The change is packaged with risks, impact (affected pipelines/models/downstream users, effect of doing nothing), before/after validation, success criteria, and rollback/irreversibility notes. If diagnosis is inconclusive or the exact change is not evidenced, recommend further investigation instead of a fix.
9. **Approval package → STOP** – assemble an exportable package (Markdown + JSON) with approval status `Awaiting human approval`. The workflow ends here; no approval-accepting execution path exists.

## Confidence

`score(h) = prior(h) + Σ_sources strongest_support + Σ_sources strongest_refute` (independent source buckets: metrics/logs/changes/data/topology/timing). Confidence is softmax over hypotheses including `UNKNOWN` (`softmax_temperature: 0.35` in v2).

Guardrails (configurable in `config/scoring.yaml`):
- fixed-score `UNKNOWN`, cap at 0.5 when <2 independent sources support the top hypothesis;
- `INCONCLUSIVE` when UNKNOWN wins, top score < `0.55`, margin over UNKNOWN < `0.10`, or confidence < `0.45`.

Reports label confidence as **"uncalibrated evidence score"** until calibrated on benchmark runs.

## Read-only enforcement

- Investigator runs on `investigator_net`, an isolated Docker bridge with IP masquerading disabled (`172.31.250.0/24`); only the local UI port is published. `alertmanager` is attached only to `platform` and forwards alerts through the one-way `alert-relay` (which blocks Alertmanager API paths with 403). `scripts/netprobe.py` verifies at runtime that Prometheus, Alertmanager (TCP + HTTP write paths), `alert-relay` API paths, Postgres, source-api, and external DNS/HTTPS are unreachable while `gateway:8090` is allowed. (Caveat: `warehouse-reader:8091`, which is read-only, currently also shares `investigator_net`.)
- No Docker socket, no shell/SSH tools, no platform or LLM credentials mounted.
- Gateway is the sole bridge: fail-closed allowlist of read operations and optional LLM completion via `/llm/complete`; credentials live in gateway only.
- Warehouse access goes through `warehouse-reader` using a **read-only Postgres role**, parameterized allowlisted templates, `BEGIN READ ONLY`, statement timeout, row limit, and PII/secret masking.
- Pipeline repo is mounted read-only (`demo/scripts/init_pipeline_repo.sh` seeds realistic commits).
- The approval package is read-only output: Markdown/JSON downloads and no approval-execution endpoint.
- Investigator writes only to its own SQLite incident store and `reports/out` volume; every tool call and LLM call is audited.

## Quickstart

Prereqs: Docker + Docker Compose + make. (Host Python is not required.)

### Run the demo

```bash
cp .env.example .env
# edit .env and add GEMINI_API_KEY if you want live LLM diagnosis
make demo-level2
```

`make demo-level2` is the headline end-to-end demo: it starts the stack, waits
for a healthy baseline, injects a repeatable fault, runs the investigator, and
ends at `Awaiting human approval` with nothing applied. See
[docs/RUNBOOK.md](docs/RUNBOOK.md) for the full walkthrough (first run, faults,
reset, ports, troubleshooting, safety).

For a no-LLM demo, keep `LLM_PROVIDER=mock` (the default); the investigator uses
a deterministic config-driven fallback and still produces evidence-based reports
(labelled in the trace).

### Run tests / checks

```bash
make lint        # ruff + mypy (Dockerized)
make test        # unit + safety (Dockerized)
make product-check   # prove the product starts and validates without demo/
```

If the Docker tool-image build is unavailable on your host, run
`make test-local` (creates a venv under `/tmp/opencode`).

### LLM configuration (optional)

Default is **no API key** (`LLM_PROVIDER=mock`). The investigator still runs real checks and deterministic scoring; the trace records the mock config-driven proposer.

To use a real model, set these in `.env` (credentials are used by `gateway`, not exposed to the investigator):

- **OpenAI:** `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-4o-mini`, `OPENAI_API_KEY=...`
- **Gemini:** `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-3.5-flash-lite`, `GEMINI_API_KEY=...`
- **Ollama (local, no key):** `LLM_PROVIDER=ollama`, `LLM_MODEL=llama3.1:8b`, `OLLAMA_BASE_URL=http://host.docker.internal:11434`
- **Anthropic (optional):** `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-sonnet-4-5`, `ANTHROPIC_API_KEY=...`

Optional safety knobs: `ALLOWED_LLM_PROVIDERS`, `ALLOWED_LLM_MODELS` (comma-separated).

Service ports (override in `.env`): Investigator UI 8088, Prometheus 9090,
Alertmanager 9093, Loki 3100, Grafana 3000, Airflow 8080, Change log 8103,
Source API 8101, Serving API 8102, Gateway 8090, Warehouse 5432. Full table in
[docs/RUNBOOK.md](docs/RUNBOOK.md#first-run--full-demo).

### Access control (bearer tokens)

The investigator API and UI are protected by bearer tokens read from `.env`
only (never in code):

- `API_AUTH_TOKEN` — protects the investigator API and UI. When set, every
  API/UI request (except `/health`) must include `Authorization: Bearer <token>`.
- `WEBHOOK_TOKEN` — protects `POST /webhook/alertmanager`. The alert-relay
  forwards alerts with this token; missing/wrong token gets `401`.

Add them to `.env` (placeholders are in `.env.example`):

```
API_AUTH_TOKEN=<choose-a-token>
WEBHOOK_TOKEN=<choose-a-token>
```

When unset, auth is disabled (local dev). The demo scripts wire both tokens
through env vars, so `make demo` and `make demo-level2` work unchanged once
`.env` defines them.

### Inject a fault / reset

```bash
make inject SCENARIO=dbt_sql_error
make reset
```

List available scenarios:

```bash
docker compose -f docker-compose.yml -f demo/docker-compose.yml --profile tools run --rm injector python -m injector.cli list
```

Full scenario descriptions, ports, and the Step C non-revert proof
(`source_api_credential`) live in
[docs/RUNBOOK.md](docs/RUNBOOK.md#injecting-faults-and-resetting).

### Resource footprint

Measured steady-state RSS of the full stack (22 containers) is ~2.2 GiB; allow **≥4 GiB RAM** for build/dbt peaks. For constrained machines, the lighter profile disables Grafana, Alloy, node-exporter, and statsd-exporter:

```bash
make demo PROFILE=lite
```

## Demo walkthrough and deliverables

See [`demo/docs/DEMO.md`](demo/docs/DEMO.md) for the live walkthrough and [`demo/scripts/demo_level2.sh`](demo/scripts/demo_level2.sh) (`make demo-level2`) for a single repeatable command from alert to approval gate, including a before/after snapshot proving the target system was not changed.

- [`docs/DESIGN.md`](docs/DESIGN.md) — architecture, scoring, safety boundaries and limitations (≤4 pages).
- [`demo/docs/REASONING_TRACE.md`](demo/docs/REASONING_TRACE.md) + [`demo/docs/examples/`](demo/docs/examples/) — annotated real reasoning traces (diagnosed, false alarm, inconclusive) and a sample [`approval_package_example.md`](demo/docs/examples/approval_package_example.md).
- [`docs/diagnosis_report.schema.json`](docs/diagnosis_report.schema.json) — versioned JSON Schema for reports.
- `reports/eval/RESULTS.md` and `reports/eval/summary.json` — A/B/C benchmark results with tuning/held-out splits and failures, generated by `EVAL_REPEATS=2 make eval`.
- [`reports/USAGE.md`](reports/USAGE.md) and [`reports/usage_report.json`](reports/usage_report.json) — usage declaration generated from the audit log by `make report`.

Each incident produces:
- `reports/out/<incident_id>/report.json` (schema-validated, versioned; includes `remediation` and `approval_package`)
- `reports/out/<incident_id>/report.md`, `report.html`
- `reports/out/<incident_id>/approval_package.md`, `approval_package.json` (exportable approval package)
- `reports/out/<incident_id>/trace.json` (hypotheses, tool calls, LLM calls, score changes, decisions)

The UI shows **Diagnosis → Recommendation → Approval package** in plain language, with the `Awaiting human approval` status visible and export buttons for Markdown/JSON. Likely cause, affected component, confidence band (`Low`/`Medium`/`High`), proposed fix, risks, impact, validation, and rollback are shown without scores or IDs; scores, hypothesis IDs, evidence IDs, timeline, reasoning trace, and audit events live in the collapsed **Technical details** section.

### UI

| Overview | Diagnosed incident (approval status) |
|---|---|
| ![Incidents overview dashboard](demo/docs/screenshots/overview.png) | ![Diagnosed incident page](demo/docs/screenshots/incident-diagnosed.png) |

| Recommendation (proposed fix) | Approval package (export and gate) |
|---|---|
| ![Recommendation section](demo/docs/screenshots/incident-approval-gate.png) | ![Approval package section](demo/docs/screenshots/incident-approval-package.png) |

| Inconclusive incident | Technical details (expanded) |
|---|---|
| ![Inconclusive incident page](demo/docs/screenshots/incident-inconclusive.png) | ![Expanded technical details section](demo/docs/screenshots/incident-technical-details.png) |

## Add a connector / check / scenario

### New check
1. Add a class in `services/investigator/investigator/checks/` implementing `check_type`, `source_kind`, and `run(...)`.
2. Register it in `checks/registry.py`.
3. Add weight mapping in `config/scoring.yaml` if needed.
4. Add a unit test.

### New connector / data source
1. Add an allowlisted read-only endpoint in `services/gateway/gateway/main.py`.
2. Add a client method in `investigator/connectors/gateway_client.py`.
3. Use it from a check; never give investigator direct credentials.

### New scenario
1. Add a function in `demo/services/injector/injector/cli.py` and register it in `SCENARIOS`.
2. Emit realistic changes through the change-log where appropriate.
3. Add/extend `demo/evaluation/scenarios.yaml` (expected labels are harness-only and never seen by the investigator).

## Evaluation

```bash
make eval
EVAL_REPEATS=2 make eval
```

Resets baseline, injects each scenario from `demo/evaluation/scenarios.yaml`,
waits for reports, and compares A (logs-in-prompt), B (retrieval + one prompt),
and C (full agent). Metrics and results land in `reports/eval/`
(`summary.json` and `RESULTS.md`), including failures and separate held-out
results. Mock vs live provider notes and the mock-vs-live behaviour are in
[docs/RUNBOOK.md](docs/RUNBOOK.md#evaluation-short).

## Tests and lint

```bash
make test        # unit + safety (Dockerized)
make test-e2e    # requires running platform; includes runtime network-isolation probe
make lint        # ruff + mypy
make report      # usage declaration from the audit log
```

If the Docker tool-image build is unavailable on your host, run `make test-local` (creates a venv under `/tmp/opencode`).

Safety tests (`tests/safety/`) verify gateway fail-closed allowlists, warehouse-reader identifier validation/read-only SQL rules, Alertmanager relay blocking, and prompt-injection delimiting/non-propagation. Unit tests (`tests/unit/`) check redaction and no scenario-name hardcoding; runtime network isolation is verified by `netprobe` inside `make test-e2e`. GitHub Actions CI runs `tests/unit` and `tests/safety` only.

## Documentation

- [docs/RUNBOOK.md](docs/RUNBOOK.md) — operator walkthrough: run the agent and the demo (`make demo-level2`), inject and reset faults, scenario list, product-only mode (`make product-check`), evaluation (`make eval`), troubleshooting, and the safety summary.
- [docs/DESIGN.md](docs/DESIGN.md) — architecture, scoring, safety boundaries and limitations (≤4 pages).
- [`demo/docs/DEMO.md`](demo/docs/DEMO.md) — live demo walkthrough.
- [`demo/docs/REASONING_TRACE.md`](demo/docs/REASONING_TRACE.md) + [`demo/docs/examples/`](demo/docs/examples/) — annotated real reasoning traces (diagnosed, false alarm, inconclusive) and a sample [`approval_package_example.md`](demo/docs/examples/approval_package_example.md).
- [`docs/diagnosis_report.schema.json`](docs/diagnosis_report.schema.json) — versioned JSON Schema for reports.
- [`reports/USAGE.md`](reports/USAGE.md) and [`reports/usage_report.json`](reports/usage_report.json) — usage declaration generated from the audit log by `make report`.

## Limitations

- GCP faults are **simulated locally** (fake-gcs, toxiproxy, local failure injection). Real GCP logging/monitoring connectors are not implemented/tested; interfaces allow read-only roles to be added.
- Confidence is an **uncalibrated evidence score** unless benchmark calibration is run.
- The deterministic mock proposer is for offline demos; real hypothesis quality depends on the configured model.
- Some checks are generic heuristics (baseline z-score, log pattern count) and may be insufficient for novel failures; `INCONCLUSIVE` is an expected outcome.
- The agent recommends and packages changes only; a human must review, approve, and apply any change outside this system. Unknown impact or dependency data is labelled `unknown` rather than inferred.

## Related work

- HolmesGPT / observability LLM agents: query observability data with LLMs. This project differs by graph-scoped, baseline-bounded hypothesis testing, deterministic scoring, and explicit `INCONCLUSIVE` behaviour.
- SRE incident copilots/runbook bots: often recommendation-oriented; this system is read-only by construction and stops at an explicit human approval gate instead of executing a fix.
- Data observability tools (freshness/quality monitors): provide signals; this system correlates signals + changes + lineage + checks into a causal diagnosis.

## License

This project is licensed under **Apache-2.0** — see [`LICENSE`](LICENSE). It is permissive, widely used for platform/agent tooling, includes an explicit patent grant, and is compatible with the declared Python dependencies and container images.

Grafana and Loki are **AGPL-3.0** runtime dependencies used as unmodified official container images; they are not relicensed by this project's Apache-2.0 license. See [`THIRD_PARTY.md`](THIRD_PARTY.md) for the full inventory and AGPL obligations.
