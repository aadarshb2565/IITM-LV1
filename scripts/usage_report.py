from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DB = Path("data/incidents.db")  # when run on host; in docker use /data/incidents.db


def main() -> None:
    db = Path("/data/incidents.db") if Path("/data/incidents.db").exists() else DB
    if not db.exists():
        print("No incident DB found. Run the system first.")
        return
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT kind, payload_json FROM audit_log ORDER BY id ASC").fetchall()
    model_calls = []
    tool_calls = 0
    for r in rows:
        if r["kind"] == "llm_call":
            model_calls.append(json.loads(r["payload_json"]))
        if r["kind"] == "tool_call":
            tool_calls += 1
    report = {
        "llm_calls": len(model_calls),
        "tool_calls": tool_calls,
        "models_used": sorted({f"{m.get('provider')}:{m.get('model')}" for m in model_calls}),
        "prompt_versions": sorted({str(m.get("prompt_version")) for m in model_calls}),
        "notes": "Token counts depend on provider response; see audit log for per-call details.",
    }
    Path("reports").mkdir(exist_ok=True)
    Path("reports/usage_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
