# Knowledge base (blank example template)

Admin-authored Markdown runbooks and human-reviewed past incidents for **this installation**
live here. The investigator retrieves them with deterministic BM25 filtered to the graph
neighbourhood of the symptom. Retrieved text is context for the LLM, **not evidence** for
a diagnosis; claims require retrieved tool evidence with evidence IDs.

- `runbooks/` – general operational guides (no incident-specific answers).
- `past_incidents/` – only incidents that a human has reviewed and approved (`reviewed: true`).

The example product installation ships with no knowledge files. The demo knowledge base
lives under `demo/knowledge/` and is mounted only when the demo overlay is enabled.
