# Evaluation Results (Real Run)

- Generated: `2026-12-25T09:40:30.505185+00:00`
- Provider: `mock` / model `mock-deterministic` / temperature `0.0` / seed `API has no seed parameter / not set`
- Prompt versions: `{'propose_hypotheses': 'v1', 'refine_hypotheses': 'v1', 'summarize_report': 'v1'}`
- Scoring config version: `2`
- Repeats per scenario: `2`, total runs: `20`
- Split: tuning=['dbt_sql_error', 'source_outage', 'schema_drift', 'bad_data', 'freshness_staleness', 'false_alarm_metric_blip'], held_out=['storage_unavailable', 'false_alarm_config_touch', 'red_herring_then_dbt_error', 'ambiguous_inconclusive']

Confidence values are **uncalibrated evidence scores** computed by deterministic code (not by the LLM).

| Method | Verdict acc | False-alarm rate | Domain acc | Component acc | Correct abstentions | Confident-but-wrong | Mean latency (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| A_logs_prompt | 0.800 | 0.000 | 0.600 | 0.400 | 0 | 0 | 0.09 |
| B_retrieval_prompt | 0.800 | 0.000 | 0.600 | 0.400 | 0 | 0 | 0.1 |
| C_full_agent | 0.600 | 0.000 | 0.400 | 0.400 | 2 | 0 | 150.59 |

## Results by split

| Split | Method | N | Verdict acc | Domain acc | Component acc | Correct abstentions | Confident-but-wrong |
|---|---|---:|---:|---:|---:|---:|---:|
| tuning | A_logs_prompt | 12 | 0.833 | 0.500 | 0.333 | 0 | 0 |
| tuning | B_retrieval_prompt | 12 | 0.833 | 0.500 | 0.333 | 0 | 0 |
| tuning | C_full_agent | 12 | 0.583 | 0.250 | 0.250 | 0 | 0 |
| held_out | A_logs_prompt | 8 | 0.750 | 0.750 | 0.500 | 0 | 0 |
| held_out | B_retrieval_prompt | 8 | 0.750 | 0.750 | 0.500 | 0 | 0 |
| held_out | C_full_agent | 8 | 0.625 | 0.625 | 0.625 | 2 | 0 |

## Per-scenario (full agent C)

| Scenario | Split | Expected verdict | Actual verdict | Status | Conf | Verdict OK | Domain OK | Component OK |
|---|---|---|---|---|---:|---|---|---|
| dbt_sql_error | tuning | REAL | REAL | DIAGNOSED | 0.594 | True | True | True |
| dbt_sql_error | tuning | REAL | None | error | 0.000 | False | False | False |
| source_outage | tuning | REAL | None | error | 0.000 | False | False | False |
| source_outage | tuning | REAL | None | error | 0.000 | False | False | False |
| schema_drift | tuning | REAL | REAL | DIAGNOSED | 0.597 | True | False | False |
| schema_drift | tuning | REAL | REAL | DIAGNOSED | 0.597 | True | False | False |
| bad_data | tuning | REAL | REAL | DIAGNOSED | 0.547 | True | False | False |
| bad_data | tuning | REAL | REAL | DIAGNOSED | 0.547 | True | False | False |
| freshness_staleness | tuning | REAL | None | error | 0.000 | False | False | False |
| freshness_staleness | tuning | REAL | None | error | 0.000 | False | False | False |
| false_alarm_metric_blip | tuning | FALSE_ALARM | FALSE_ALARM | DIAGNOSED | 0.600 | True | True | True |
| false_alarm_metric_blip | tuning | FALSE_ALARM | FALSE_ALARM | DIAGNOSED | 0.600 | True | True | True |
| storage_unavailable | held_out | REAL | None | error | 0.000 | False | False | False |
| storage_unavailable | held_out | REAL | None | error | 0.000 | False | False | False |
| false_alarm_config_touch | held_out | FALSE_ALARM | FALSE_ALARM | DIAGNOSED | 0.600 | True | True | True |
| false_alarm_config_touch | held_out | FALSE_ALARM | FALSE_ALARM | DIAGNOSED | 0.600 | True | True | True |
| red_herring_then_dbt_error | held_out | REAL | REAL | DIAGNOSED | 0.594 | True | True | True |
| red_herring_then_dbt_error | held_out | REAL | None | error | 0.000 | False | False | False |
| ambiguous_inconclusive | held_out | REAL | REAL | INCONCLUSIVE | 0.248 | True | True | True |
| ambiguous_inconclusive | held_out | REAL | REAL | INCONCLUSIVE | 0.248 | True | True | True |

## Failures and limitations

- `dbt_sql_error` (C_full_agent): expected REAL, got None (status=None, conf=None)
- `source_outage` (C_full_agent): expected REAL, got None (status=None, conf=None)
- `source_outage` (C_full_agent): expected REAL, got None (status=None, conf=None)
- `freshness_staleness` (C_full_agent): expected REAL, got None (status=None, conf=None)
- `freshness_staleness` (C_full_agent): expected REAL, got None (status=None, conf=None)
- `false_alarm_metric_blip` (A_logs_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `false_alarm_metric_blip` (B_retrieval_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `false_alarm_metric_blip` (A_logs_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `false_alarm_metric_blip` (B_retrieval_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `storage_unavailable` (C_full_agent): expected REAL, got None (status=None, conf=None)
- `storage_unavailable` (C_full_agent): expected REAL, got None (status=None, conf=None)
- `false_alarm_config_touch` (A_logs_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `false_alarm_config_touch` (B_retrieval_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `false_alarm_config_touch` (A_logs_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `false_alarm_config_touch` (B_retrieval_prompt): expected FALSE_ALARM, got REAL (status=None, conf=0.6)
- `red_herring_then_dbt_error` (C_full_agent): expected REAL, got None (status=None, conf=None)

- Hidden/held-out scenarios were never used for tuning hypotheses, prompts, or weights.
- With `LLM_PROVIDER=mock`, A and B use a labelled deterministic offline stub; C uses the config-driven mock proposer plus real typed checks and deterministic scoring.
- GCP faults are local simulations (fake-gcs / toxiproxy).
