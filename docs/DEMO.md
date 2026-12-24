# Demo Script (Live)

## 0. Start

```bash
cp .env.example .env
make demo
```

Open the investigator UI: http://localhost:8088/

LLM options (set in `.env` before `make demo`):
- Default: `LLM_PROVIDER=mock` (no key) — deterministic fallback + real checks/scoring.
- OpenAI: `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-4o-mini`, `OPENAI_API_KEY=...`
- Gemini: `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-1.5-flash`, `GEMINI_API_KEY=...`
- Ollama (local): `LLM_PROVIDER=ollama`, `LLM_MODEL=llama3.1:8b`, `OLLAMA_BASE_URL=http://host.docker.internal:11434`
- Anthropic (optional): `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-sonnet-4-5`, `ANTHROPIC_API_KEY=...`

## 1. Show healthy baseline

- Airflow: http://localhost:18080/ (admin/admin) — DAG `daily_pipeline` should run successfully.
- Prometheus: http://localhost:9090/ — alerts should be mostly inactive.
- Loki: http://localhost:3100/
- Change log: http://localhost:8103/changes

## 2. Inject a fault (example: dbt SQL error)

```bash
make inject SCENARIO=dbt_sql_error
```

What happens:
- injector modifies the dbt staging model to include a nonexistent column (simulated bad code change)
- injector records a change-log event (looks like an ordinary code/config change)
- next Airflow/dbt run fails
- Prometheus alert fires
- Alertmanager webhooks investigator
- investigator runs Observe/Detect/Diagnose

## 3. Show diagnosis

In UI (http://localhost:8088/):
- incident appears
- open report: verdict, severity, domain, timeline, causal chain
- evidence includes exact queries/results (task run failure, log pattern, change correlation, schema/data checks as applicable)
- confidence is deterministic “uncalibrated evidence score”
- rejected hypotheses and missing evidence shown

Files:
- `reports/out/<incident_id>/report.json` (schema: `docs/diagnosis_report.schema.json`)
- `reports/out/<incident_id>/report.md`, `report.html`
- `reports/out/<incident_id>/trace.json` — annotated walkthrough in `docs/REASONING_TRACE.md`

Generate the usage declaration from the audit log at any point:

```bash
make report   # writes reports/USAGE.md and reports/usage_report.json
```

## 4. Show false alarm / inconclusive (optional)

```bash
make reset
make inject SCENARIO=false_alarm_metric_blip
# or
make inject SCENARIO=ambiguous_inconclusive
```

False alarm produces a short report. Inconclusive case returns `INCONCLUSIVE` with missing evidence.

## 5. Reset

```bash
make reset
```

## Backup replay (no live platform)

If live services are unavailable, show a previously generated report/trace from `reports/out/`:
- open `report.html` or `report.md`
- open `trace.json` to show hypotheses, tool calls, score changes

The report includes run metadata (model/prompt/config versions). If the run used fallback/no-LLM, the trace records it explicitly.
