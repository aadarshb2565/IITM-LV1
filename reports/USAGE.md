# Usage Declaration

Generated: `2026-12-29T15:50:33.050440+00:00`
Source: `investigator SQLite audit_log (read-only mount)`
Audit window: `2026-12-29T12:08:57.984231+00:00` → `2026-12-29T15:33:07.988934+00:00`

## Counts

| Metric | Value |
|---|---:|
| incidents | 125 |
| runs | 86 |
| evidence_items | 1385 |
| audit_events | 2799 |
| tool_calls | 2376 |
| llm_calls | 81 |

## Models and prompts

- Models used: `None:None, mock:mock-fallback`
- Prompt versions: `v1`
- Prompt hashes: `004db2553b5f55c1, 06ff3bcaf55e65a5, 086436d08ea3d108, 0a1d00dea7009e46, 0dfb9f9f9cc7002e, 10cbc9d579e30054, 1dc602b9dc10afac, 20f2c0ee0653d67d, 27bcd27d88b38120, 284f48ae6f3c77b8, 2b0f05ee8eedd0cd, 2cf1ff10f35dea38, 2d9edd0c9f8be9a3, 34efb760b15cfe91, 37f5e6f70e8d5921, 3d2e9c8cb9ea7774, 40504785727a26d7, 48d69f50869f14ef, 4a870d74165321f6, 4aef4d0f1effacce, 5db38990ab8b1006, 5fd306b161a7193c, 603d5d9a2b75706d, 647462479d552839, 7266439265ea4867, 77af3df41694501e, 7996a6cb7f5ffb3b, 7df66a57592cab91, 7fd2c286c56cb8fb, 81a5a13b09e3412b, 8d17172c2199dc60, 8dec6df53a937bc9, 8e8cd0ce6dee5bf4, 94103cfd1c69d1c5, 975475256bc595c7, 9c5a6e86e36bfb0f, 9cc5d1cf47a80c86, a1a158f373165e78, a498c2893abc9fda, a51351531e3e4dd7, aead0ac85a23f814, b2f9fa5d04251304, b80493350dca8242, cb381940d2761b6a, cb479c9cfe85ac0f, cd35aa2a0440adb8, cf21b586b0faa8dc, d2b593a950cc1aa3, d3912c5f766b0255, d49398de20e255ee, da54a4db3c0d91d1, db20af8bc3e3cc2c, dbe4370509e63d94, e0533c2f981c3b32, e13e95756d1c9e48, e1efd5f80ac86dc7, e2a7d210367878f2, e3a7e0f32de676d1, e4084de3318a53ff, eed092daac1f1e4c, f70b757617577c8b, f9962618c9da4cf4, fe24e683dd3f34dd, ff5668de170dff70`
- Sampling configurations: `{"max_tokens": "[REDACTED]", "seed": null, "temperature": 0.0}; {"max_tokens": null, "seed": null, "temperature": null}`
- Reported tokens: input=0, output=0

## Tool calls by tool

| Tool | Calls |
|---|---:|
| `airflow.dag_runs` | 402 |
| `change_log.list` | 793 |
| `code_diff.list` | 555 |
| `loki.query_range` | 437 |
| `prometheus.alerts` | 150 |
| `prometheus.query_range` | 39 |

## Notes

- Every tool call and LLM call is audited by the investigator to SQLite; this declaration is derived solely from that audit log.
- With LLM_PROVIDER=mock (default), model='mock-deterministic' is a labelled offline stub; no external model or API key is used.
- Confidence is computed by deterministic code from check outcomes, never by an LLM.
- The agent detects and diagnoses incidents, then produces evidence-backed remediation recommendations and an exportable approval package, and stops at 'Awaiting human approval'; no changes are applied.
