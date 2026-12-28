# Demo Script (Live — alert to approval gate)

One repeatable failure scenario (`dbt_sql_error`) demonstrates the full Level 2 incident-agent flow: alert → detection and diagnosis → evidence-backed remediation recommendation → exportable approval package → **STOP at `Awaiting human approval`**, with proof that nothing in the target system changed.

## 0. Start

```bash
cp .env.example .env
make demo-level2
```

`make demo-level2` runs [`scripts/demo_level2.sh`](../scripts/demo_level2.sh): it resets to a healthy baseline, injects `dbt_sql_error`, compares a before/after snapshot of the target pipeline repo (Git HEAD + SHA-256 of every dbt SQL model), waits for the report and approval package, and prints the approval gate result. If the snapshot differs, the script fails.

Open the investigator UI: http://localhost:8088/

LLM options (set in `.env` before `make demo-level2`; default is `mock` with no key):
- Default: `LLM_PROVIDER=mock` — deterministic proposer + real checks/scoring.
- OpenAI: `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-4o-mini`, `OPENAI_API_KEY=...`
- Gemini: `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-1.5-flash`, `GEMINI_API_KEY=...`
- Ollama (local): `LLM_PROVIDER=ollama`, `LLM_MODEL=llama3.1:8b`, `OLLAMA_BASE_URL=http://host.docker.internal:11434`
- Anthropic (optional): `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-sonnet-4-5`, `ANTHROPIC_API_KEY=...`

## 1. Show healthy baseline

- Airflow: http://localhost:18080/ (admin/admin) — DAG `daily_pipeline` succeeds.
- Prometheus: http://localhost:9090/ — no firing alerts.
- Loki: http://localhost:3100/
- Change log: http://localhost:8103/changes

## 2. Inject the repeatable fault

```bash
make reset
make inject SCENARIO=dbt_sql_error
```

What happens (all simulated locally, no real cloud credentials):
- injector edits a dbt staging model to reference a nonexistent column and records a change-log event
- the next Airflow/dbt run fails
- Prometheus fires `PipelineTaskFailed`; Alertmanager webhooks the investigator
- the investigator runs Observe → Detect → Diagnose → Recommend → Approval package → STOP

## 3. Show diagnosis → recommendation → approval package

In the UI (http://localhost:8088/), open the incident:
- **Diagnosis**: plain-language likely cause, affected component, Low/Medium/High confidence, and readable evidence labels (task failure, log pattern, change correlation, diff).
- **Recommendation**: exact proposed patch (collapsible diff) plus human steps, risks, affected pipelines/models/downstream users (unknowns labelled `unknown`), effect of doing nothing, before/after validation, and rollback/irreversibility notes.
- **Approval package**: `Awaiting human approval` status and export buttons for Markdown and JSON.
- **Technical details**: collapsed section with scores, IDs, timeline, reasoning trace, and audit events.

Expected result for `dbt_sql_error` with default config: `DIAGNOSED`, `REAL`, `PROPOSED_FIX`, `AWAITING_HUMAN_APPROVAL`.

Files:
- `reports/out/<incident_id>/report.json` (schema: `docs/diagnosis_report.schema.json`)
- `reports/out/<incident_id>/approval_package.md` and `approval_package.json` (downloadable from `/incidents/<incident_id>/approval-package.md` and `/incidents/<incident_id>/approval-package`)
- `reports/out/<incident_id>/report.md`, `report.html`, `trace.json`

## 4. Prove nothing was applied

- `make demo-level2` prints identical `Target snapshot before diagnosis` and `Target snapshot after diagnosis` lines (Git HEAD + dbt SQL checksums).
- There is no approval-execution endpoint: `POST /incidents/<id>/approve` returns 404/405.
- Generate the usage declaration (derived solely from the read-only audit log):

```bash
make report   # writes reports/USAGE.md and reports/usage_report.json
```

## 5. Show inconclusive / false alarm (optional)

```bash
make reset
make inject SCENARIO=ambiguous_inconclusive
```

An inconclusive diagnosis produces `FURTHER_INVESTIGATION` (no proposed diff) with the same `Awaiting human approval` gate; a false alarm likewise does not propose a fix.

## 6. Reset

```bash
make reset
```

## Backup replay (no live platform)

If live services are unavailable, open `report.html` or `approval_package.md` from `reports/out/<incident_id>/`, plus `trace.json` for hypotheses, tool calls, and score changes. Run metadata records model/prompt/config versions and whether a fallback or mock proposer was used.
