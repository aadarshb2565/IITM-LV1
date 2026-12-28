# Runbook — running the Level 2 incident agent and demo

This is the single operator walkthrough for Incident Intelligence, a read-only
**Level 2 incident agent for data pipelines**. It detects and diagnoses incidents
using a dependency/lineage graph, tests falsifiable hypotheses with real read-only
tool calls, and produces an evidence-backed diagnosis report plus a remediation
recommendation — always stopping at **Awaiting human approval**. It never applies
a change.

The product is demonstrated on a simulated Airflow and dbt data platform under
`demo/`. It is not claimed to work on any stack without operator-supplied config
(`config/topology.yaml`, `config/architecture.md`, prompts) and connector wiring.

## Prerequisites

- Docker + Docker Compose + make. Host Python is not required.
- A copy of `.env` created from `.env.example`:

```bash
cp .env.example .env
```

- For live LLM diagnosis, add a Gemini API key to `.env`:

```text
GEMINI_API_KEY=<your Gemini API key>
LLM_PROVIDER=gemini
LLM_MODEL=gemini-1.5-flash
```

The key name and base URL match `.env.example` exactly (`GEMINI_API_KEY`,
`GEMINI_BASE_URL`). **Never print, log, or commit the key value.** `.env` is
gitignored and must stay out of version control.

Default is `LLM_PROVIDER=mock`: no API key, deterministic offline fallback.
The investigator still runs real checks and deterministic scoring; the trace is
labelled as rule-based fallback.

## First run — full demo

Headline command (repeatable, alert → diagnosis → remediation recommendation →
approval gate → STOP):

```bash
cp .env.example .env
# edit .env and add GEMINI_API_KEY if you want live LLM diagnosis
make demo-level2
```

`make demo-level2` runs `demo/scripts/demo_level2.sh` and does the following,
step by step:

1. **Stack start** — brings up the demo platform (source API, fake-GCS landing
   zone, Postgres warehouse, Airflow + dbt, Prometheus, Loki, Alertmanager,
   change log, warehouse-reader, gateway, investigator UI) plus the injector.
2. **Seed pipeline repo** — `demo/scripts/init_pipeline_repo.sh` creates a
   realistic Git history for code-diff evidence (mounted read-only to the
   investigator).
3. **Baseline wait** — waits for a quiet, healthy baseline (no firing alerts,
   no recent failed Airflow tasks, marts fresh) before injecting anything, so
   prior scenarios cannot contaminate evidence.
4. **Fault injection** — injects the repeatable `dbt_sql_error` fault by
   default (a broken dbt staging SQL model, committed to the pipeline repo and
   reflected in the live dbt project).
5. **Investigation** — the investigator ingests the `PipelineTaskFailed` alert,
   detects a `REAL` verdict, builds a topology-bounded snapshot, proposes and
   tests hypotheses, scores evidence deterministically, and reaches a
   `DIAGNOSED` verdict.
6. **Fix proposal** — proposes a fix (default path is a `code_revert` of the
   correlated commit; see "Injecting faults" for the non-revert proof).
7. **Approval gate** — builds an exportable approval package at
   `AWAITING_HUMAN_APPROVAL`. The workflow ends here; nothing is applied.

Where the UI lives (ports from `.env.example`):

| Service | URL |
|---|---|
| Investigator UI | http://localhost:8088/ |
| Prometheus | http://localhost:9090/ |
| Alertmanager | http://localhost:9093/ |
| Loki | http://localhost:3100/ |
| Grafana | http://localhost:3000/ (admin/admin) |
| Airflow | http://localhost:8080/ (admin/admin) |
| Change log | http://localhost:8103/ |

End state: the incident ends at **Awaiting human approval**, and the target
system is verified unchanged before and after diagnosis (before/after snapshot
comparison in `demo_level2.sh`). No changes are applied.

## Injecting faults and resetting

Inject another fault into a running demo:

```bash
make inject SCENARIO=<name>
```

Restore the platform to a clean healthy baseline (this also rewrites the demo
pipeline repo SQL back to its good baseline):

```bash
make reset
```

List available injector scenarios:

```bash
docker compose -f docker-compose.yml -f demo/docker-compose.yml --profile tools run --rm injector python -m injector.cli list
```

Injectable scenarios (one line each), from
`demo/services/injector/injector/cli.py`:

| Scenario | What it does |
|---|---|
| `dbt_sql_error` | Breaks the dbt staging SQL model (default demo fault; fix path is `code_revert`). |
| `source_api_credential` | Expires the upstream API credential (401); **Step C non-revert proof — the correct fix is `manual_step` (credential rotation), not a code revert.** |
| `source_outage` | Source API returns 500 errors. |
| `schema_drift` | Source API payload contract changes (amount_cents → total_amount). |
| `bad_data` | Upstream emits anomalous/invalid order records. |
| `warehouse_lock` | Holds an ACCESS EXCLUSIVE lock on raw.orders (contention simulation). |
| `dag_pause` | Pauses the `daily_pipeline` DAG (scheduler/config change). |
| `freshness_staleness` | Makes marts stale and pauses the pipeline. |
| `false_alarm_metric_blip` | Transient freshness blip then recovery (false-alarm candidate). |
| `false_alarm_config_touch` | Harmless config metadata change + transient alert (false-alarm candidate). |
| `red_herring_then_dbt_error` | Harmless change followed by a real transformation failure. |
| `storage_unavailable` | Object storage unavailability simulation (local GCS-like). |
| `ambiguous_inconclusive` | Persistent freshness delay with no supporting causal evidence (inconclusive candidate). |
| `reset` | Restores the healthy baseline (not an injected fault). |

## Product-only mode (no demo)

The product core starts and validates without `demo/`:

```bash
make product-check
```

This runs `docker compose -f docker-compose.yml --env-file .env config -q`
and validates startup config (topology/scoring/domains/llm.yaml, prompt files,
architecture-vs-config consistency) against the blank example templates in
`config/`. It proves the product does not depend on `demo/`.

Running the product against a real stack today means the operator supplies:

- `config/topology.yaml` — services, datasets, dependencies, code repository
  path, orchestration settings (DAG IDs, schemas, timestamp column).
- `config/architecture.md` — admin-authored description with Services, Datasets,
  Connections, Code and log locations, Conventions, and Protected areas sections
  (required at startup).
- `prompts/*.txt` — versioned generic prompts (propose/refine/summarize/propose
  fix), referenced by `config/llm.yaml`.
- Connector wiring — read-only upstream endpoints exposed through the gateway
  allowlist (Prometheus, Loki, Airflow, change log, warehouse-reader, object
  storage).

**Remote evidence connectors are not built yet.** The gateway exposes a
fail-closed allowlist of read operations, but concrete production connectors
beyond the demo wiring are interface-level only and not claimed as tested. Say
that plainly: the agent is demonstrated on the simulated Airflow/dbt platform;
supporting another stack is operator work (config + connectors), not a
out-of-the-box capability.

## Evaluation (short)

Benchmark the full agent against simpler baselines (logs-in-prompt,
retrieval+one-prompt) using demo scenarios from `demo/evaluation/scenarios.yaml`:

```bash
make eval
EVAL_REPEATS=2 make eval
```

`make eval` resets the baseline, injects each scenario, waits for reports, and
compares A/B/C. Results land in `reports/eval/` (`summary.json` and
`RESULTS.md`), including failures and separate held-out results.

Mock vs live provider: with `LLM_PROVIDER=mock` (default), baselines A/B use a
labelled deterministic offline stub and C uses the config-driven mock proposer
plus real typed checks and deterministic scoring. With a live provider
configured in `.env`, C uses the live model. Confidence is an uncalibrated
evidence score unless benchmark calibration is run.

## Troubleshooting

- **Logs:** `make logs` tails all service logs (`docker compose logs -f
  --tail=200`). `make ps` lists services.
- **LLM errors:** every LLM call is retried once (two attempts total) on
  transient gateway/provider failures (502/503/504, timeout/transport). If the
  fix proposal still fails or is invalid, the agent falls back to the
  deterministic revert builder and sets `llm_fallback_reason`; the fix stage is
  never silently dropped. A fallback appears in the UI as "Rule-based fallback"
  on the incident row and in the trace as an LLM call with
  `purpose=propose_fix` / `propose_hypotheses_fallback` and `status=error`.
- **Stale runtime files:** `demo/platform/dbt/models/staging/stg_orders.sql`
  may show as modified after live injector runs — that is injector state (the
  broken/good SQL is written during fault injection/reset), not a source change.
  `make reset` regenerates it. Do not `gitignore` or hand-edit the tracked seed
  file.
- **`.env` requirement:** `make test`, `make product-check`, and the demo
  scripts all read `--env-file .env`. Always run `make setup` first (or `cp
  .env.example .env`) so `.env` exists. `.env` is created from `.env.example`;
  LLM stays `mock` unless you add a key. No real secrets belong in the
  workflow or version control.

## Safety summary

- **Read-only by design:** the investigator has no Docker socket, no shell/SSH,
  no direct credentials, and no endpoint to apply, run, merge, or deploy
  anything. It proposes an exact change for human review and stops at
  `Awaiting human approval`; there is no execution endpoint.
- **Network isolation:** the investigator runs on an isolated Docker bridge with
  IP masquerading disabled; only the local UI port is published. The gateway is
  the sole bridge to platform read APIs and optional LLM completion.
- **Secrets only in `.env`:** credentials live in `.env` (gitignored) and are
  used by the gateway, never exposed to the investigator. `.env.example` holds
  only placeholder names.
- **Audit trail:** every tool call, LLM call, knowledge retrieval, and diagnosis
  completion is appended to the SQLite incident store and written to
  `reports/out/<incident_id>/` (`report.json`, `trace.json`, `report.md`,
  `report.html`, `approval_package.json`, `approval_package.md`).
- `scripts/usage_report.py` (`make report`) derives `reports/USAGE.md` and
  `reports/usage_report.json` solely from the audit log.
