# Usage Declaration

Generated: `2026-12-24T17:17:55.386297+00:00`
Source: `investigator SQLite audit_log (read-only mount)`
Audit window: `2026-12-24T16:55:42.977114+00:00` → `2026-12-24T17:17:20.146112+00:00`

## Counts

| Metric | Value |
|---|---:|
| incidents | 18 |
| runs | 15 |
| evidence_items | 140 |
| audit_events | 315 |
| tool_calls | 244 |
| llm_calls | 19 |

## Models and prompts

- Models used: `mock:mock-deterministic`
- Prompt versions: `v1`
- Prompt hashes: `0575dd1d1ff5aee7, 073e9898f4f3c71f, 0ac08952bca565b5, 204e1ca6c9444f99, 2189643929f90891, 433226f9a4795102, 4391381c2b293c3f, 5e3a23b41c9f8bba, 6baaf458aa12ec99, 6f3c431310ea00ee, 7b40e9584de718af, 8a69394c0e38e984, a30b6a9f5d4755ff, a3b8f7548312bbdb, b2567915c1f03eca, cf4f30b1b4e2b2a0, d301b20dbbf06ff0, f3f303ec0eaaecdf, f4c753a27d246efa`
- Sampling configurations: `{"max_tokens": 2000, "seed": null, "temperature": 0.0}`
- Reported tokens: input=0, output=0

## Tool calls by tool

| Tool | Calls |
|---|---:|
| `airflow.dag_runs` | 44 |
| `change_log.list` | 82 |
| `code_diff.list` | 36 |
| `loki.query_range` | 47 |
| `prometheus.alerts` | 26 |
| `prometheus.query` | 9 |

## Notes

- Every tool call and LLM call is audited by the investigator to SQLite; this declaration is derived solely from that audit log.
- With LLM_PROVIDER=mock (default), model='mock-deterministic' is a labelled offline stub; no external model or API key is used.
- Confidence is computed by deterministic code from check outcomes, never by an LLM.
- This system is Level 1 only: no remediation recommendations or approval workflow.
