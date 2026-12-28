from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import aiosqlite

from investigator.redaction import redact_obj

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
  incident_id TEXT PRIMARY KEY,
  dedupe_key TEXT NOT NULL,
  state TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_incidents_dedupe ON incidents(dedupe_key);
CREATE INDEX IF NOT EXISTS idx_incidents_state ON incidents(state);

CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  incident_id TEXT NOT NULL,
  status TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  started_at TEXT NOT NULL,
  completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_incident ON runs(incident_id);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  incident_id TEXT,
  run_id TEXT,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_incident ON audit_log(incident_id);

CREATE TABLE IF NOT EXISTS evidence (
  evidence_id TEXT PRIMARY KEY,
  incident_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_incident ON evidence(incident_id);
"""


class IncidentStore:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    async def init(self) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.executescript(SCHEMA)
            await db.commit()

    async def upsert_incident(self, payload: dict[str, Any]) -> None:
        payload = redact_obj(payload)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT INTO incidents(incident_id, dedupe_key, state, title, payload_json, created_at, updated_at)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(incident_id) DO UPDATE SET
                  dedupe_key=excluded.dedupe_key,
                  state=excluded.state,
                  title=excluded.title,
                  payload_json=excluded.payload_json,
                  updated_at=excluded.updated_at
                """,
                (
                    payload["incident_id"],
                    payload["dedupe_key"],
                    payload["state"],
                    payload["title"],
                    json.dumps(payload, default=str),
                    payload["created_at"],
                    payload["updated_at"],
                ),
            )
            await db.commit()

    async def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute("SELECT payload_json FROM incidents WHERE incident_id=?", (incident_id,))
            row = await cur.fetchone()
            return json.loads(row[0]) if row else None

    async def find_open_by_dedupe(self, dedupe_key: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                "SELECT payload_json FROM incidents WHERE dedupe_key=? AND state IN ('OPEN','INVESTIGATING') ORDER BY updated_at DESC LIMIT 1",
                (dedupe_key,),
            )
            row = await cur.fetchone()
            return json.loads(row[0]) if row else None

    async def list_incidents(self, limit: int = 100) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                "SELECT payload_json FROM incidents ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            )
            rows = await cur.fetchall()
            return [json.loads(r[0]) for r in rows]

    async def save_run(self, payload: dict[str, Any]) -> None:
        payload = redact_obj(payload)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT INTO runs(run_id, incident_id, status, payload_json, started_at, completed_at)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(run_id) DO UPDATE SET
                  status=excluded.status,
                  payload_json=excluded.payload_json,
                  completed_at=excluded.completed_at
                """,
                (
                    payload["run_id"],
                    payload["incident_id"],
                    payload["status"],
                    json.dumps(payload, default=str),
                    payload["started_at"],
                    payload.get("completed_at"),
                ),
            )
            await db.commit()

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute("SELECT payload_json FROM runs WHERE run_id=?", (run_id,))
            row = await cur.fetchone()
            return json.loads(row[0]) if row else None

    async def list_runs_for_incident(self, incident_id: str) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                "SELECT payload_json FROM runs WHERE incident_id=? ORDER BY started_at DESC",
                (incident_id,),
            )
            rows = await cur.fetchall()
            return [json.loads(r[0]) for r in rows]

    async def append_audit(self, *, ts: str, kind: str, payload: dict[str, Any], incident_id: str | None = None, run_id: str | None = None) -> None:
        payload = redact_obj(payload)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT INTO audit_log(ts, incident_id, run_id, kind, payload_json) VALUES(?,?,?,?,?)",
                (ts, incident_id, run_id, kind, json.dumps(payload, default=str)),
            )
            await db.commit()

    async def list_audit(self, incident_id: str | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.path) as db:
            if incident_id:
                cur = await db.execute(
                    "SELECT ts, incident_id, run_id, kind, payload_json FROM audit_log WHERE incident_id=? ORDER BY id ASC LIMIT ?",
                    (incident_id, limit),
                )
            else:
                cur = await db.execute(
                    "SELECT ts, incident_id, run_id, kind, payload_json FROM audit_log ORDER BY id ASC LIMIT ?",
                    (limit,),
                )
            rows = await cur.fetchall()
            return [
                {"ts": r[0], "incident_id": r[1], "run_id": r[2], "kind": r[3], "payload": json.loads(r[4])}
                for r in rows
            ]

    async def save_evidence(self, incident_id: str, payload: dict[str, Any]) -> None:
        payload = redact_obj(payload)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT OR REPLACE INTO evidence(evidence_id, incident_id, payload_json, created_at) VALUES(?,?,?,?)",
                (payload["evidence_id"], incident_id, json.dumps(payload, default=str), payload["collected_at"]),
            )
            await db.commit()

    async def list_evidence(self, incident_id: str) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                "SELECT payload_json FROM evidence WHERE incident_id=? ORDER BY created_at ASC",
                (incident_id,),
            )
            rows = await cur.fetchall()
            return [json.loads(r[0]) for r in rows]
