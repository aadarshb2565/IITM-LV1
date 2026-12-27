# Reasoning Traces (Level 2 incident agent)

Every investigation writes a machine-readable reasoning trace alongside the diagnosis report:

- `reports/out/<incident_id>/trace.json` — `run` (model, prompt versions, sampling, config versions), `decision_trace` (detect / triage / hypothesize / check / score / refine), `tool_calls` (audited gateway calls), `llm_calls` (audited LLM calls).
- `reports/out/<incident_id>/report.json`, `report.md`, `report.html` — schema-validated diagnosis report.
- UI: `http://localhost:8088/incidents/<incident_id>` renders both the report and the trace, with links to `/trace`, `/audit`, `/report.md`, `/report.html`.

Checked-in examples captured from real runs (mock provider, scoring config v2):

| Case | Report | Trace |
|---|---|---|
| Diagnosed `dbt_sql_error` (`inc_20261224170842_a9e1d8eb`) | `docs/examples/report_diagnosed_dbt_sql_error.json` | `docs/examples/trace_diagnosed_dbt_sql_error.json` |
| False alarm (`inc_20261224170727_59c439d4`) | `docs/examples/report_false_alarm.json` | `docs/examples/trace_false_alarm.json` |
| Inconclusive (`inc_20261224171112_1adeea2e`) | `docs/examples/report_inconclusive.json` | `docs/examples/trace_inconclusive.json` |

## Example 1: Diagnosed fault (REAL, confidence 0.594)

Run `run_fb04710c8450`, `model=mock-deterministic`, `scoring=2`, temperature `0.0`, 24 audited tool calls, 1 audited LLM call.

1. **Detect** — Alertmanager delivered `PipelineTaskFailed` (`service=airflow-scheduler`, `severity=high`). Evidence `ev_detect_inc_20261224170842_a9e1d8eb` recorded `firing_count=1, resolved_count=0`. Live signal evidence `ev_detect_signals_inc_20261224170842_a9e1d8eb` recorded `still_firing=True, failed_tasks=1, hard_failure=True`. Verdict `REAL`, domain `pipeline_failure`, severity `medium`.
2. **Triage** — `ev_triage_inc_20261224170842_a9e1d8eb` recorded seeds `['prometheus', 'landing_zone', 'airflow_webserver']`, neighborhood size 13, and 2 change-log items inside the current baseline boundary. The boundary is derived from the last generic baseline-reset marker so evidence from earlier injected faults cannot leak into this scenario.
3. **Hypothesise** — 5 config-valid hypotheses (H1–H5) across `pipeline_failure`, `schema_or_contract_change`, `sql_or_transformation_error`, `service_degradation_or_misconfiguration`, and `api_failure_rate_limit_or_dependency`, plus the fixed-score `H_UNKNOWN`. Knowledge retrieval (BM25 over runbooks and human-reviewed past incidents, filtered to the graph neighbourhood) was logged as `knowledge_retrieval` context-not-evidence. Snapshot/logs/changes were passed to the LLM inside `<untrusted_data>` delimiters.
4. **Test** — Typed read-only checks ran through the gateway. For the winning hypothesis H3 (`dbt_runner`, `sql_or_transformation_error`):
   - `log_pattern` → `SUPPORTS` (`log_error_pattern` +0.35), `ev_log_acea161f61c6`: 30 matching log lines from Loki.
   - `task_run_history` → `SUPPORTS` (`task_failure` +0.50), `ev_task_04a009127274`: `Airflow daily_pipeline: 1 runs, states={'failed': 1}`.
   - `change_correlation` → `SUPPORTS` (`change_correlation` +0.50), `ev_change_88d4940104b6`: 1 change for `component=dbt_runner`.
   - `code_diff_correlation` → `SUPPORTS` (`code_diff_correlation` +0.35), `ev_codediff_51d20bca8e87`: 1 commit ("Adjust staging order projection").
   - Competing H4 (`postgres_warehouse`) was also refuted on `resource_saturation` (`weak_refute` −0.25, `db_connections=1.0` vs threshold 90).
5. **Score** — Deterministic code aggregated strongest support/refute per independent source bucket (here logs +0.35, topology +0.50, changes +0.50 → score `1.35`; `H_UNKNOWN` fixed score `0.0`). Softmax with temperature `0.35` gave H3 confidence `0.5943`, labelled **"uncalibrated evidence score"**. The ≥2 independent support sources cap (0.50) did not bind. Status `DIAGNOSED`, verdict `REAL`.
6. **Report** — Causal chain and every `evidence_id` cited by the top hypothesis exist in the report's evidence array. Missing evidence is listed explicitly (`No usable metrics evidence collected.`, `No usable data evidence collected.`, `Check unavailable: dependency_health`).

## Example 2: False alarm (FALSE_ALARM, confidence 0.600)

`inc_20261224170727_59c439d4` began with a low-severity `PipelineFreshnessWarning` (soft threshold breach). Detect collected 3 tool calls and **0 LLM calls**:

- `firing_count=1`, `resolved_count=1`, `still_firing=False`, `failed_tasks=0`, `hard_failure=False`, `severity=low`.

Because there was no hard failure and the soft alert was no longer firing, the engine emitted a short `FALSE_ALARM` report with **no root-cause hypothesis or causal chain** and the note *"No persistent fault signature; alert may be transient/noise."* Confidence is a detection-level score, explicitly *not* a root-cause diagnosis.

## Example 3: Inconclusive abstention (INCONCLUSIVE, confidence 0.251)

`inc_20261224171112_1adeea2e` produced 40 audited tool calls and 3 LLM calls across 2 bounded refinement rounds. No failed Airflow runs, no code commits, and no usable metrics/data evidence were found; `log_pattern` and `dependency_health` were `UNAVAILABLE`.

- Best hypothesis H4 (`dbt_runner`, `sql_or_transformation_error`) reached score `0.35` from logs (+0.35) and changes (+0.50) offset by `weak_refute` penalties (−0.25 each from `task_run_history` and `code_diff_correlation`).
- Softmax confidence `0.251` fell below the configured `inconclusive_below_confidence: 0.45` threshold in `config/scoring.yaml`.

The report is marked `INCONCLUSIVE`, includes `missing_evidence`, has no causal chain, and does not present a root cause.

## Scope boundary

Each diagnosis is followed by a read-only remediation recommendation and an exportable approval package (`approval_package.json`, `approval_package.md`; see [`examples/approval_package_example.md`](examples/approval_package_example.md)) derived from the cited evidence. The recommendation proposes an exact diff and human validation/rollback steps only when evidence supports a specific change; otherwise it recommends further investigation. The package always stops at `Awaiting human approval`: no approval-execution endpoint exists and no change is ever applied by this system.
