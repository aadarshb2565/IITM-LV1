# Evaluation Results (Real Run)

- Generated: `2026-12-29T13:50:24.311009+00:00`
- Provider: `gemini` / model `gemini-3.6-flash` / temperature `0.0` / seed `API has no seed parameter / not set`
- Prompt versions: `{'propose_hypotheses': 'v1', 'refine_hypotheses': 'v1', 'summarize_report': 'v1', 'propose_fix': 'v1'}`
- Scoring config version: `2`
- Repeats per scenario: `1`, total runs: `9`
- Split: tuning=['dbt_sql_error', 'source_outage', 'schema_drift', 'bad_data', 'freshness_staleness', 'false_alarm_metric_blip'], held_out=['false_alarm_config_touch', 'red_herring_then_dbt_error', 'ambiguous_inconclusive']

Confidence values are **uncalibrated evidence scores** computed by deterministic code (not by the LLM).

| Method | Verdict acc | False-alarm rate | Domain acc | Component acc | Correct abstentions | Confident-but-wrong | Wrong | Errors | Timeouts | Mean latency (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A_logs_prompt | 0.000 | 0.000 | 0.000 | 0.000 | 0 | 0 | 0 | 9 | 0 | n/a |
| B_retrieval_prompt | 0.000 | 0.000 | 0.000 | 0.000 | 0 | 0 | 0 | 9 | 0 | n/a |
| C_full_agent | 0.778 | 0.000 | 0.778 | 0.667 | 1 | 0 | 5 | 0 | 0 | 64.67 |

## Results by split

| Split | Method | N | Verdict acc | Domain acc | Component acc | Correct abstentions | Confident-but-wrong | Wrong | Errors | Timeouts |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| tuning | A_logs_prompt | 6 | 0.000 | 0.000 | 0.000 | 0 | 0 | 0 | 6 | 0 |
| tuning | B_retrieval_prompt | 6 | 0.000 | 0.000 | 0.000 | 0 | 0 | 0 | 6 | 0 |
| tuning | C_full_agent | 6 | 0.833 | 0.667 | 0.500 | 0 | 0 | 4 | 0 | 0 |
| held_out | A_logs_prompt | 3 | 0.000 | 0.000 | 0.000 | 0 | 0 | 0 | 3 | 0 |
| held_out | B_retrieval_prompt | 3 | 0.000 | 0.000 | 0.000 | 0 | 0 | 0 | 3 | 0 |
| held_out | C_full_agent | 3 | 0.667 | 1.000 | 1.000 | 1 | 0 | 1 | 0 | 0 |

## Per-scenario (full agent C)

| Scenario | Split | Expected verdict | Actual verdict | Status | Outcome | Conf | Verdict OK | Domain OK | Component OK | Detail |
|---|---|---|---|---|---|---:|---|---|---|---|
| dbt_sql_error | tuning | REAL | REAL | DIAGNOSED | ok | 0.474 | True | True | True |  |
| source_outage | tuning | REAL | REAL | DIAGNOSED | ok | 0.469 | True | True | True |  |
| schema_drift | tuning | REAL | REAL | INCONCLUSIVE | wrong_prediction | 0.041 | True | False | False | domain expected=['schema_or_contract_change'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown |
| bad_data | tuning | REAL | REAL | INCONCLUSIVE | wrong_prediction | 0.041 | True | False | False | domain expected=['bad_source_data'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown |
| freshness_staleness | tuning | REAL | REAL | INCONCLUSIVE | wrong_prediction | 0.040 | True | True | False | component expected=airflow_scheduler actual=unknown |
| false_alarm_metric_blip | tuning | FALSE_ALARM | REAL | INCONCLUSIVE | wrong_prediction | 0.089 | False | True | True | verdict expected=FALSE_ALARM actual=REAL |
| false_alarm_config_touch | held_out | FALSE_ALARM | REAL | INCONCLUSIVE | wrong_prediction | 0.040 | False | True | True | verdict expected=FALSE_ALARM actual=REAL |
| red_herring_then_dbt_error | held_out | REAL | REAL | DIAGNOSED | ok | 0.474 | True | True | True |  |
| ambiguous_inconclusive | held_out | REAL | REAL | INCONCLUSIVE | ok | 0.350 | True | True | True |  |

## Failures and limitations

- `dbt_sql_error` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `dbt_sql_error` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `source_outage` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `source_outage` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `schema_drift` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `schema_drift` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `schema_drift` (C_full_agent, `wrong_prediction`): expected REAL, got REAL (status=INCONCLUSIVE, conf=0.041364) — domain expected=['schema_or_contract_change'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown
- `bad_data` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `bad_data` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `bad_data` (C_full_agent, `wrong_prediction`): expected REAL, got REAL (status=INCONCLUSIVE, conf=0.041364) — domain expected=['bad_source_data'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown
- `freshness_staleness` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `freshness_staleness` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `freshness_staleness` (C_full_agent, `wrong_prediction`): expected REAL, got REAL (status=INCONCLUSIVE, conf=0.039598) — component expected=airflow_scheduler actual=unknown
- `false_alarm_metric_blip` (A_logs_prompt, `error`): expected FALSE_ALARM, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `false_alarm_metric_blip` (B_retrieval_prompt, `error`): expected FALSE_ALARM, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `false_alarm_metric_blip` (C_full_agent, `wrong_prediction`): expected FALSE_ALARM, got REAL (status=INCONCLUSIVE, conf=0.089177) — verdict expected=FALSE_ALARM actual=REAL
- `false_alarm_config_touch` (A_logs_prompt, `error`): expected FALSE_ALARM, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `false_alarm_config_touch` (B_retrieval_prompt, `error`): expected FALSE_ALARM, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `false_alarm_config_touch` (C_full_agent, `wrong_prediction`): expected FALSE_ALARM, got REAL (status=INCONCLUSIVE, conf=0.039598) — verdict expected=FALSE_ALARM actual=REAL
- `red_herring_then_dbt_error` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `red_herring_then_dbt_error` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `ambiguous_inconclusive` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502
- `ambiguous_inconclusive` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '502 Bad Gateway' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/502

- Hidden/held-out scenarios were never used for tuning hypotheses, prompts, or weights.
- With `LLM_PROVIDER=mock`, A and B use a labelled deterministic offline stub; C uses the config-driven mock proposer plus real typed checks and deterministic scoring.
- GCP faults are local simulations (fake-gcs / toxiproxy).
