from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Change Log", version="0.1.0")
DB_PATH = os.environ.get("CHANGE_LOG_DB", "/data/change_log.db")
SEED_DIR = Path(os.environ.get("SEED_DIR", "/seed"))


class ChangeEvent(BaseModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source: str
    component: str
    change_type: str
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)
    actor: str = "system"


def _conn() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init() -> None:
    with _conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS changes (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              ts TEXT NOT NULL,
              source TEXT NOT NULL,
              component TEXT NOT NULL,
              change_type TEXT NOT NULL,
              summary TEXT NOT NULL,
              details_json TEXT NOT NULL,
              actor TEXT NOT NULL
            )
            """
        )
        conn.commit()
        cur = conn.execute("SELECT COUNT(*) FROM changes")
        count = cur.fetchone()[0]
        if count == 0 and SEED_DIR.exists():
            seed_file = SEED_DIR / "changes.json"
            if seed_file.exists():
                items = json.loads(seed_file.read_text(encoding="utf-8"))
                for item in items:
                    conn.execute(
                        "INSERT INTO changes(ts,source,component,change_type,summary,details_json,actor) VALUES(?,?,?,?,?,?,?)",
                        (
                            item.get("timestamp"),
                            item.get("source", "seed"),
                            item.get("component", "unknown"),
                            item.get("change_type", "unknown"),
                            item.get("summary", ""),
                            json.dumps(item.get("details", {})),
                            item.get("actor", "system"),
                        ),
                    )
                conn.commit()


@app.on_event("startup")
def startup() -> None:
    _init()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    with _conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
    return PlainTextResponse(f"# TYPE change_log_events_total counter\nchange_log_events_total {count}\n")


@app.get("/changes")
def list_changes(
    since: str | None = None,
    until: str | None = None,
    component: str | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    q = "SELECT ts,source,component,change_type,summary,details_json,actor FROM changes WHERE 1=1"
    args: list[Any] = []
    if since:
        q += " AND ts >= ?"
        args.append(since)
    if until:
        q += " AND ts <= ?"
        args.append(until)
    if component:
        q += " AND component = ?"
        args.append(component)
    q += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    with _conn() as conn:
        rows = conn.execute(q, args).fetchall()
    items = []
    for r in rows:
        items.append(
            {
                "timestamp": r["ts"],
                "source": r["source"],
                "component": r["component"],
                "change_type": r["change_type"],
                "summary": r["summary"],
                "details": json.loads(r["details_json"]),
                "actor": r["actor"],
            }
        )
    return {"items": items, "count": len(items)}


@app.post("/changes")
def add_change(event: ChangeEvent) -> dict[str, Any]:
    # This endpoint is used by the injector to simulate deploy/config/code changes.
    # It is NOT exposed to the investigator network.
    with _conn() as conn:
        conn.execute(
            "INSERT INTO changes(ts,source,component,change_type,summary,details_json,actor) VALUES(?,?,?,?,?,?,?)",
            (
                event.timestamp.isoformat(),
                event.source,
                event.component,
                event.change_type,
                event.summary,
                json.dumps(event.details),
                event.actor,
            ),
        )
        conn.commit()
    return {"status": "ok"}
