---
title: Knowledge Index
tags: index, platform
---

# Knowledge base

Markdown runbooks and **human-reviewed** past incidents. Retrieved via deterministic BM25
filtered to the graph neighbourhood of the symptom. Retrieved text is context for the LLM,
**not evidence** for a diagnosis; claims require retrieved tool evidence with evidence IDs.

- `runbooks/` – general operational guides (no incident-specific answers).
- `past_incidents/` – only incidents that a human has reviewed and approved (`reviewed: true`).
