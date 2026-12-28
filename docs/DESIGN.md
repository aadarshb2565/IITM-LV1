# Design (Level 2 incident agent — Observe → Detect → Diagnose → Recommend → Approval gate)

## 1. Scope and architecture

This is a read-only Incident Intelligence **advisor** for a demo data platform. It detects incidents, investigates with a dependency/lineage graph, tests falsifiable hypotheses via real read-only tool calls, and emits an evidence-backed diagnosis or an explicit `INCONCLUSIVE`. It then builds an evidence-backed remediation recommendation (or further-investigation recommendation) and an exportable approval package that stops at `Awaiting human approval`. It **never** mutates code, config, or infrastructure, and has no path to apply, rerun, merge, or deploy an approved change.

### Components

- **Demo data platform (Docker Compose, `demo/platform/`, overlay `demo/docker-compose.yml`)**
  - `source-api`: mock upstream orders/customers API with controllable fault modes.
  - `fake-gcs-server` + `toxiproxy`: local object-storage landing zone and network fault simulation (GCP-like, not real GCP).
  - `postgres`: warehouse (`raw`, `staging`, `marts`, `ops` schemas).
  - `airflow-*` + `dbt`: `daily_pipeline` ingestion and transformation.
  - `serving-api`: downstream mart consumer for impact simulation.
  - `prometheus` + `alertmanager` + exporters + `metrics-exporter`: metrics and alerts.
  - `loki` + `alloy`: log aggregation; Alloy ships Airflow task logs.
  - `grafana`: observability UI.
  - `change-log`: append-only change/deploy/config event store.
- **Investigator (`services/investigator/`, advisor)**
  - FastAPI service receiving Alertmanager webhooks and serving a small read-only UI.
  - Plain Python state machine: **Intake → Detect → Triage → Hypothesise → Test → Refine → Diagnose → Recommend → Approval package → STOP**.
  - Own SQLite incident store (`/data/incidents.db`): incidents, runs, evidence, and append-only audit log.
  - Writes versioned `report.json`, `report.md`, `report.html`, `trace.json`, `approval_package.json`, `approval_package.md` to `reports/out/<incident_id>/`.
- **Read-only enforcement boundary**
  - `gateway` (`services/gateway/`): fail-closed allowlist of read operations plus `/llm/complete` for optional LLM providers (`mock`, `openai`, `gemini`, `ollama`, `anthropic`). Holds all platform/LLM credentials.
  - `warehouse-reader` (`services/warehouse_reader/`): read-only Postgres role, allowlisted parameterized templates, identifier validation, `BEGIN READ ONLY`, statement timeout, row limit, PII/secret masking.
  - `demo/platform/pipeline_repo` mounted read-only for code-diff evidence; seeded with realistic commits by `demo/scripts/init_pipeline_repo.sh`.

### Network isolation

`investigator_net` is an internal-purpose Docker bridge (`172.31.250.0/24`, `enable_ip_masquerade: "false"`). The investigator is attached **only** to this network; `gateway` bridges platform read APIs (and, until Step 2 moves LLM calls beside the investigator, `/llm/complete`). `alertmanager` is attached only to `platform` so its unauthenticated API on port 9093 is unreachable from `investigator_net`; webhooks enter via the one-way `alert-relay` (`scripts/alert_relay.py`), which forwards only `POST /webhook/alertmanager` and rejects Alertmanager API paths with 403. No Docker socket, shell/SSH, platform credentials, or LLM keys are mounted in the investigator. `scripts/netprobe.py` (run by `make test-e2e`) probes Prometheus, Alertmanager (TCP + HTTP write paths), `alert-relay` Alertmanager API paths, Postgres, source-api, and external DNS/HTTPS as blocked while `gateway:8090` is reachable. Caveat: `warehouse-reader:8091` (read-only) currently shares `investigator_net` and is not yet isolated from direct access.

## 2. Detection, investigation, diagnosis

### Intake and Detect

Alertmanager posts firing/resolved alerts to the webhook. Intake deduplicates by a deterministic key (alertname/service/table/dag context) so repeats join one incident. Detect gathers minimal evidence (firing/resolved counts, live firing alerts, recent failed DAG runs) and computes:

- **Verdict**: `FALSE_ALARM` when severity is soft, there is no hard failure (no recent failed tasks, no high/critical firing alert), and the alert resolved or is no longer firing; otherwise `REAL` for firing alerts or `UNCERTAIN`.
- **Failure domain**: multi-label classification from the generic keyword taxonomy in `config/domains.yaml` (including `other`).
- **Severity**: derived from downstream blast radius, domain, and symptom rules.

Soft-severity resolution notices trigger a final classification so transient blips are not left with a premature `REAL` verdict. A 20s debounce (`config/scoring.yaml`) lets short flaps settle before scoring. False alarms produce a short report with no root-cause hypothesis or causal chain.

### Baseline boundary and Triage

Generic operational reset markers in the change log (`change_type: reset`) define the start of the current baseline. Checks and triage clip their look-back to that boundary (capped by each check's configured window) so stale changes, commits, logs, or failed runs from earlier scenarios cannot contaminate a new investigation. No scenario names or incident-specific rules are encoded in investigator code.

Triage walks the dependency/lineage graph in `demo/config/topology.yaml` for the demo (blank example `config/topology.yaml` for a product install) from symptom labels, computes neighbourhood and blast radius, and collects a time-bounded snapshot via gateway: alerts, log samples, Airflow runs, schema columns, freshness/stats, and change-log items.

### Hypothesise

The LLM system prompt includes the admin-authored architecture description (`config/architecture.md` for a product install, `demo/config/architecture.md` for the demo; path via `ARCHITECTURE_PATH`): services, connections, code/log locations, conventions and protected areas, plus relevant admin-authored docs from `ADMIN_DOCS_DIR` when configured. At startup, `investigator/startup_validation.py` validates all `config/*.yaml` with Pydantic schemas and cross-checks them against the architecture description (services, datasets, dependencies, code repository path, prompt files), failing fast with a clear list of mismatches. The user prompt carries redacted, compact JSON context plus delimited `<untrusted_data>` blocks for logs, changes, and retrieved knowledge. Knowledge is markdown runbooks and human-reviewed past incidents (`knowledge/` for an install, `demo/knowledge/` for the demo) retrieved by BM25 filtered to the graph neighbourhood (`investigator/knowledge/bm25.py`); retrieval is audit-logged as **context, not evidence**. The LLM proposes 3–6 structured hypotheses (component, failure domain, mechanism, causal chain, disconfirming check, typed checks), Pydantic-validated against the versioned prompt. Invalid output or `LLM_PROVIDER=mock` falls back to a labelled config-driven deterministic proposer. Every LLM call is audited with provider, model, prompt version/hash, sampling, timestamps, and status.

### Test

Code executes typed read-only checks through the gateway: `metric_baseline`, `log_pattern`, `change_correlation`, `code_diff_correlation`, `schema_diff`, `data_stats`, `freshness`, `task_run_history`, `dependency_health`, `resource_saturation`. Each returns `SUPPORTS`, `REFUTES`, or `UNAVAILABLE` with query, time range, value, weight name/value from `config/scoring.yaml`, and evidence IDs. `UNAVAILABLE` contributes zero weight; missing data is never treated as support.

### Refine and Diagnose

Bounded LLM refinement (in `config/scoring.yaml`: ≤2 rounds, ≤8 LLM calls, ≤40 tool calls, ≤6 hypotheses, ≤4 checks/hypothesis) may add checks or reject hypotheses. Deterministic code ranks hypotheses; the report includes timeline, ranked hypotheses, causal chain (only when `DIAGNOSED`), rejected hypotheses, cited evidence IDs, `missing_evidence`, and `recommended_next_checks` (further read-only observations only).

## 2b. Remediation recommendation and approval gate

`investigator/engine/remediation.py` builds a `RemediationRecommendation` and `ApprovalPackage` from the diagnosis and its cited evidence (no LLM write/execution tools, no scenario-specific rules):

- **Fix proposal** — when `status == DIAGNOSED`, verdict is `REAL`, the top hypothesis is not `H_UNKNOWN`, confidence is sufficient, and evidence is cited, the agent proposes a fix. The LLM (versioned prompt `prompts/propose_fix_v1.txt`, added to `config/llm.yaml` `prompt_versions` and validated at startup) receives the top hypothesis, causal chain, cited evidence, trusted `architecture.md`/`topology.yaml`, and runbook text as untrusted context, and returns a strict-JSON fix proposal. One retry is attempted on transient failure. Every proposal is strictly validated by `investigator/engine/fix_validation.py` before entering the report: schema parse, every target resolves to a service/dataset/path declared in `topology.yaml`/`architecture.md`, every cited `evidence_id` exists in collected evidence, diffs must be valid unified diffs, and diffs may never target protected areas (credential stores/secrets, production DB writes/migrations, alert silences, monitoring mutations, gateway allowlist changes). Invalid output or a failed call falls back to the existing deterministic revert builder, with `llm_fallback_reason` set; the fix stage is never silently dropped.
- **Change types** — `ProposedChange.change_type` is constrained to `code_revert` (reverse a correlated commit's diff), `config_change` (a declared config/credential location; never a protected area), `manual_step` (numbered human instructions, `diff=null`, explicitly non-automatable, flagged `protected` when it references a protected area such as credential rotation), or `investigation` (no fix, further read-only steps only). Patches/diffs may never target protected areas.
- **Fix branch** — proposes the change (diff or manual steps) plus numbered human review steps, lists risks, cites supporting evidence, derives impact from topology (affected pipelines/models/downstream users, effect of doing nothing), gives before/after validation and success criteria, and records rollback steps plus irreversible/unknown considerations.
- **Further-investigation branch** — when diagnosis is inconclusive, evidence is weak, or no exact fix is evidenced. Returns `FURTHER_INVESTIGATION` with read-only next steps and no proposed diff; it never guesses a fix.
- **Unknowns** — dependency, consumer, and post-fix outcome information that is not observed is explicitly marked `unknown` rather than invented.
- **Approval package** — always `AWAITING_HUMAN_APPROVAL`, exportable via `/incidents/{id}/approval-package` (JSON) and `/incidents/{id}/approval-package.md` (Markdown), and displayed in the UI with status `Awaiting human approval`. Manual-step changes render as "Human action required"; there is no endpoint that accepts approval or executes changes; the workflow stops here.

## 3. Confidence scoring (deterministic)

Weights and thresholds live in versioned `config/scoring.yaml` (v2, `softmax_temperature: 0.35`); the LLM never sets confidence.

`score(h) = prior(h) + Σ_source strongest_support(source,h) + Σ_source strongest_refute(source,h)`

Independent source buckets: `metrics`, `logs`, `changes`, `data`, `topology`, `timing`. `UNKNOWN` has a fixed score of `0.0`. Confidence is softmax over all hypotheses including `UNKNOWN`. Guardrails:

- confidence capped at `0.50` when fewer than 2 independent sources support the top hypothesis;
- `INCONCLUSIVE` when `UNKNOWN` wins, top score `< 0.55`, margin over `UNKNOWN` `< 0.10`, or confidence `< 0.45`.

Reports label the value **"uncalibrated evidence score"** until calibrated on benchmark runs. See `demo/docs/REASONING_TRACE.md` and `demo/docs/examples/` for annotated real traces (diagnosed, false alarm, inconclusive).

## 4. Safety, audit, and observability of the agent

- Gateway fail-closed query validation and endpoint/template allowlists; warehouse read-only transaction, timeout, row limit, identifier validation, and masking.
- Untrusted data (logs, commit messages, changes, ticket-like text) is redacted and delimited (fences and `</untrusted_data>` breakouts are escaped); safety tests verify delimiter integrity and that injected text in change-log evidence cannot enter remediation or approval instructions, and e2e `test_06` checks this on a live report.
- Every tool call, LLM call, knowledge retrieval, and diagnosis completion is appended to the SQLite audit log. `scripts/usage_report.py` (`make report`) derives `reports/USAGE.md` and `reports/usage_report.json` solely from this log.
- Tests: `make test` (unit + safety), `make test-e2e` (live platform + runtime `netprobe` isolation), `make lint` (ruff + mypy), `make eval` (A/B/C benchmark with tuning/held-out splits). GitHub Actions CI runs only the containerized unit and safety suites (not e2e, netprobe, lint, or eval).

## 5. Limitations

- GCP faults are simulated locally (fake-gcs, toxiproxy, injected modes); real GCP connectors are interface-level only and not claimed as tested.
- LLM hypothesis quality depends on model/prompt; deterministic scoring prevents the LLM from setting confidence.
- Metrics are exported by a simple polling exporter; a production deployment would use native instrumentation.
- Confidence is not calibrated without labeled benchmark runs; reports say so explicitly.
- Generic heuristics may be insufficient for novel failures; `INCONCLUSIVE` is an expected, safe outcome.
- Fix proposals depend on the configured model/prompt and are strictly validated before reaching a report; invalid proposals fall back to the deterministic revert builder. Manual steps require a human to execute them outside this system.
- The agent suggests changes only; a human must review, approve, apply, and validate them outside this system. Impact beyond observed topology and evidence is marked `unknown`.
