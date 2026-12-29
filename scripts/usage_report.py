"""Generate a usage declaration from the investigator's SQLite audit log.

Run via `make report` (inside the `tools` container, which mounts investigator_data read-only).
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def find_db() -> Path:
    for candidate in [Path("/data/incidents.db"), ROOT / "data" / "incidents.db"]:
        if candidate.exists():
            return candidate
    return ROOT / "data" / "incidents.db"


def main() -> None:
    db = find_db()
    if not db.exists():
        print("No incident DB found. Run the system first (make demo).")
        return
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    audit_rows = conn.execute("SELECT ts, kind, payload_json FROM audit_log ORDER BY id ASC").fetchall()
    incidents = conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
    runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    evidence = conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]

    tool_calls: list[dict[str, Any]] = []
    llm_calls: list[dict[str, Any]] = []
    kinds: Counter[str] = Counter()
    for row in audit_rows:
        kinds[row["kind"]] += 1
        try:
            payload = json.loads(row["payload_json"])
        except Exception:
            continue
        if row["kind"] == "tool_call":
            tool_calls.append(payload)
        elif row["kind"] == "llm_call":
            llm_calls.append(payload)

    per_tool = Counter(str(c.get("tool") or "unknown") for c in tool_calls)
    models = sorted({f"{m.get('provider')}:{m.get('model')}" for m in llm_calls})
    prompts = sorted({str(m.get("prompt_version")) for m in llm_calls if m.get("prompt_version")})
    prompt_hashes = sorted({str(m.get("prompt_hash")) for m in llm_calls if m.get("prompt_hash")})
    sampling = sorted({
        json.dumps({"temperature": m.get("temperature"), "max_tokens": m.get("max_tokens"), "seed": m.get("seed")}, sort_keys=True)
        for m in llm_calls
    })
    input_tokens = sum(
        int(m.get("input_tokens") or 0)
        for m in llm_calls
        if str(m.get("input_tokens") or "").isdigit()
    )
    output_tokens = sum(
        int(m.get("output_tokens") or 0)
        for m in llm_calls
        if str(m.get("output_tokens") or "").isdigit()
    )
    ts_values = [str(r["ts"]) for r in audit_rows if r["ts"]]
    report = {
        "declaration": "Incident Intelligence (incident agent for data pipelines) — usage declaration",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "investigator SQLite audit_log (read-only mount)",
        "audit_window": {"first_event": min(ts_values) if ts_values else None, "last_event": max(ts_values) if ts_values else None},
        "counts": {
            "incidents": incidents,
            "runs": runs,
            "evidence_items": evidence,
            "audit_events": len(audit_rows),
            "tool_calls": len(tool_calls),
            "llm_calls": len(llm_calls),
        },
        "audit_event_kinds": dict(sorted(kinds.items())),
        "tool_calls_by_tool": dict(sorted(per_tool.items())),
        "models_used": models,
        "prompt_versions": prompts,
        "prompt_hashes": prompt_hashes,
        "sampling": [json.loads(s) for s in sampling],
        "tokens": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                   "note": "Reported when the provider returns token counts; mock provider reports 0."},
        "notes": [
            "Every tool call and LLM call is audited by the investigator to SQLite; this declaration is derived solely from that audit log.",
            "With LLM_PROVIDER=mock (default), model='mock-deterministic' is a labelled offline stub; no external model or API key is used.",
            "Confidence is computed by deterministic code from check outcomes, never by an LLM.",
            "The agent detects and diagnoses incidents, then produces evidence-backed remediation recommendations and an exportable approval package, and stops at 'Awaiting human approval'; no changes are applied.",
        ],
    }

    out_dir = ROOT / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "usage_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Usage Declaration",
        "",
        f"Generated: `{report['generated_at']}`",
        f"Source: `{report['source']}`",
        f"Audit window: `{report['audit_window']['first_event']}` → `{report['audit_window']['last_event']}`",
        "",
        "## Counts",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]
    for k, v in report["counts"].items():
        lines.append(f"| {k} | {v} |")
    lines += ["", "## Models and prompts", "", f"- Models used: `{', '.join(models) or 'none'}`",
              f"- Prompt versions: `{', '.join(prompts) or 'none'}`",
              f"- Prompt hashes: `{', '.join(prompt_hashes) or 'none'}`",
              f"- Sampling configurations: `{'; '.join(sampling) or 'none'}`",
              f"- Reported tokens: input={input_tokens}, output={output_tokens}",
              "", "## Tool calls by tool", "", "| Tool | Calls |", "|---|---:|"]
    for tool, count in report["tool_calls_by_tool"].items():
        lines.append(f"| `{tool}` | {count} |")
    lines += ["", "## Notes", ""] + [f"- {n}" for n in report["notes"]] + [""]
    (out_dir / "USAGE.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
