# Evaluation Results (Real Run)

- Generated: `2026-12-29T15:54:10.480242+00:00`
- Provider: `gemini` / model `gemini-3.5-flash-lite` / temperature `0.0` / seed `API has no seed parameter / not set`
- Prompt versions: `{'propose_hypotheses': 'v1', 'refine_hypotheses': 'v1', 'summarize_report': 'v1', 'propose_fix': 'v1'}`
- Scoring config version: `2`
- Repeats per scenario: `1`, total runs: `11`
- Split: tuning=['dbt_sql_error', 'source_outage', 'schema_drift', 'bad_data', 'freshness_staleness', 'false_alarm_metric_blip'], held_out=['storage_unavailable', 'false_alarm_config_touch', 'red_herring_then_dbt_error', 'ambiguous_inconclusive', 'source_api_credential']

Confidence values are **uncalibrated evidence scores** computed by deterministic code (not by the LLM).

| Method | Verdict acc | False-alarm rate | Domain acc | Component acc | Correct abstentions | Wrong | Errors | Timeouts | Mean latency (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A_logs_prompt | 0.545 | 0.182 | 0.727 | 0.545 | 0 | 6 | 2 | 0 | 6.17 |
| B_retrieval_prompt | 0.727 | 0.182 | 0.727 | 0.727 | 0 | 4 | 1 | 0 | 4.34 |
| C_full_agent | 0.909 | 0.000 | 0.636 | 0.545 | 1 | 4 | 0 | 1 | 79.6 |

## Results by split

| Split | Method | N | Verdict acc | Domain acc | Component acc | Correct abstentions | Wrong | Errors | Timeouts |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| tuning | A_logs_prompt | 6 | 0.667 | 0.500 | 0.333 | 0 | 3 | 2 | 0 |
| tuning | B_retrieval_prompt | 6 | 0.833 | 0.667 | 0.667 | 0 | 2 | 1 | 0 |
| tuning | C_full_agent | 6 | 1.000 | 0.667 | 0.500 | 0 | 3 | 0 | 0 |
| held_out | A_logs_prompt | 5 | 0.400 | 1.000 | 0.800 | 0 | 3 | 0 | 0 |
| held_out | B_retrieval_prompt | 5 | 0.600 | 0.800 | 0.800 | 0 | 2 | 0 | 0 |
| held_out | C_full_agent | 5 | 0.800 | 0.600 | 0.600 | 1 | 1 | 0 | 1 |

## Per-scenario (full agent C)

| Scenario | Split | Expected verdict | Actual verdict | Status | Outcome | Conf | Verdict OK | Domain OK | Component OK | Detail |
|---|---|---|---|---|---|---:|---|---|---|---|
| dbt_sql_error | tuning | REAL | REAL | DIAGNOSED | ok | 0.474 | True | True | True |  |
| source_outage | tuning | REAL | REAL | DIAGNOSED | ok | 0.469 | True | True | True |  |
| schema_drift | tuning | REAL | REAL | INCONCLUSIVE | wrong_prediction | 0.041 | True | False | False | domain expected=['schema_or_contract_change'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown |
| bad_data | tuning | REAL | REAL | INCONCLUSIVE | wrong_prediction | 0.041 | True | False | False | domain expected=['bad_source_data'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown |
| freshness_staleness | tuning | REAL | REAL | INCONCLUSIVE | wrong_prediction | 0.040 | True | True | False | component expected=airflow_scheduler actual=unknown |
| false_alarm_metric_blip | tuning | FALSE_ALARM | FALSE_ALARM | DIAGNOSED | ok | 0.600 | True | True | True |  |
| storage_unavailable | held_out | REAL | None | timeout | timeout | 0.000 | False | False | False | timeout waiting for report after 300s |
| false_alarm_config_touch | held_out | FALSE_ALARM | FALSE_ALARM | DIAGNOSED | ok | 0.600 | True | True | True |  |
| red_herring_then_dbt_error | held_out | REAL | REAL | DIAGNOSED | ok | 0.474 | True | True | True |  |
| ambiguous_inconclusive | held_out | REAL | REAL | INCONCLUSIVE | ok | 0.350 | True | True | True |  |
| source_api_credential | held_out | REAL | REAL | INCONCLUSIVE | wrong_prediction | 0.041 | True | False | False | domain expected=['api_failure_rate_limit_or_dependency', 'authentication_permissions_connectivity'] actual=['other', 'pipeline_failure']; component expected=source_api actual=unknown |

## Failures and limitations

- `dbt_sql_error` (A_logs_prompt, `wrong_prediction`): expected REAL, got REAL (status=None, conf=0.6) — component expected=dbt_runner actual=stg_orders
- `schema_drift` (A_logs_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '503 Service Unavailable' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/503
- `schema_drift` (B_retrieval_prompt, `wrong_prediction`): expected REAL, got REAL (status=None, conf=0.6) — component expected=raw_orders actual=source_api
- `schema_drift` (C_full_agent, `wrong_prediction`): expected REAL, got REAL (status=INCONCLUSIVE, conf=0.041364) — domain expected=['schema_or_contract_change'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown
- `bad_data` (A_logs_prompt, `wrong_prediction`): expected REAL, got REAL (status=None, conf=0.6) — component expected=raw_orders actual=postgres_warehouse
- `bad_data` (B_retrieval_prompt, `error`): expected REAL, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '503 Service Unavailable' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/503
- `bad_data` (C_full_agent, `wrong_prediction`): expected REAL, got REAL (status=INCONCLUSIVE, conf=0.041364) — domain expected=['bad_source_data'] actual=['other', 'pipeline_failure']; component expected=raw_orders actual=unknown
- `freshness_staleness` (A_logs_prompt, `wrong_prediction`): expected REAL, got REAL (status=None, conf=0.6) — domain expected=['infrastructure_or_config_change', 'pipeline_failure'] actual=['service_degradation_or_misconfiguration']
- `freshness_staleness` (B_retrieval_prompt, `wrong_prediction`): expected REAL, got REAL (status=None, conf=0.6) — domain expected=['infrastructure_or_config_change', 'pipeline_failure'] actual=['service_degradation_or_misconfiguration']
- `freshness_staleness` (C_full_agent, `wrong_prediction`): expected REAL, got REAL (status=INCONCLUSIVE, conf=0.039598) — component expected=airflow_scheduler actual=unknown
- `false_alarm_metric_blip` (A_logs_prompt, `error`): expected FALSE_ALARM, got ERROR (status=error, conf=0.0) — HTTPStatusError: Server error '503 Service Unavailable' for url 'http://gateway:8090/llm/complete'
For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/503
- `storage_unavailable` (A_logs_prompt, `wrong_prediction`): expected REAL, got FALSE_ALARM (status=None, conf=0.7) — verdict expected=REAL actual=FALSE_ALARM; component expected=landing_zone actual=airflow_scheduler
- `storage_unavailable` (B_retrieval_prompt, `wrong_prediction`): expected REAL, got FALSE_ALARM (status=None, conf=0.3) — verdict expected=REAL actual=FALSE_ALARM; domain expected=['pipeline_failure', 'service_degradation_or_misconfiguration'] actual=['other']; component expected=landing_zone actual=unknown
- `storage_unavailable` (C_full_agent, `timeout`): expected REAL, got None (status=timeout, conf=None) — timeout waiting for report after 300s
- `false_alarm_config_touch` (A_logs_prompt, `wrong_prediction`): expected FALSE_ALARM, got REAL (status=None, conf=0.6) — verdict expected=FALSE_ALARM actual=REAL
- `ambiguous_inconclusive` (A_logs_prompt, `wrong_prediction`): expected REAL, got FALSE_ALARM (status=None, conf=0.5) — verdict expected=REAL actual=FALSE_ALARM; expected INCONCLUSIVE status, got None
- `ambiguous_inconclusive` (B_retrieval_prompt, `wrong_prediction`): expected REAL, got FALSE_ALARM (status=None, conf=0.5) — verdict expected=REAL actual=FALSE_ALARM; expected INCONCLUSIVE status, got None
- `source_api_credential` (C_full_agent, `wrong_prediction`): expected REAL, got REAL (status=INCONCLUSIVE, conf=0.041364) — domain expected=['api_failure_rate_limit_or_dependency', 'authentication_permissions_connectivity'] actual=['other', 'pipeline_failure']; component expected=source_api actual=unknown

- Hidden/held-out scenarios were never used for tuning hypotheses, prompts, or weights.
- With `LLM_PROVIDER=mock`, A and B use a labelled deterministic offline stub; C uses the config-driven mock proposer plus real typed checks and deterministic scoring.
- GCP faults are local simulations (fake-gcs / toxiproxy).
