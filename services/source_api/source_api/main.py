from __future__ import annotations

import os
import random
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

app = FastAPI(title="Mock Source API", version="0.1.0")
DB = os.environ.get("SOURCE_API_DB", "/data/source.db")


def _conn() -> sqlite3.Connection:
    Path(DB).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def _init() -> None:
    with _conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS orders(
            order_id TEXT PRIMARY KEY, customer_id TEXT, status TEXT, amount_cents INTEGER,
            currency TEXT, event_ts TEXT, updated_at TEXT)"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS customers(
            customer_id TEXT PRIMARY KEY, email TEXT, segment TEXT, country TEXT,
            created_at TEXT, updated_at TEXT)"""
        )
        conn.execute("CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT)")
        conn.commit()
        cur = conn.execute("SELECT COUNT(*) FROM customers")
        if cur.fetchone()[0] == 0:
            _seed(conn)


def _seed(conn: sqlite3.Connection) -> None:
    now = datetime.now(UTC)
    segments = ["smb", "mid", "enterprise"]
    countries = ["US", "CA", "GB", "DE", "IN"]
    for i in range(1, 51):
        cust_id = f"C{i:04d}"
        ts = (now - timedelta(days=60 - i)).isoformat()
        conn.execute(
            "INSERT INTO customers VALUES(?,?,?,?,?,?)",
            (cust_id, f"user{i}@example.com", random.choice(segments), random.choice(countries), ts, ts),
        )
    for i in range(1, 201):
        order_id = f"O{i:05d}"
        cust_id = f"C{random.randint(1,50):04d}"
        ts = (now - timedelta(minutes=10 * i)).isoformat()
        conn.execute(
            "INSERT INTO orders VALUES(?,?,?,?,?,?,?)",
            (order_id, cust_id, random.choice(["completed", "completed", "pending", "refunded"]), random.randint(1000, 25000), "USD", ts, ts),
        )
    conn.execute("INSERT OR REPLACE INTO state(key,value) VALUES('mode','normal')")
    conn.commit()


class ModeRequest(BaseModel):
    mode: str
    error_rate: float = 0.0
    latency_ms: int = 0
    bad_rows: int = 0


@app.on_event("startup")
def startup() -> None:
    _init()


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok"}


@app.get("/control/state")
def get_state() -> dict[str, Any]:
    with _conn() as conn:
        rows = conn.execute("SELECT key,value FROM state").fetchall()
    return {r["key"]: r["value"] for r in rows}


@app.post("/control/mode")
def set_mode(req: ModeRequest) -> dict[str, Any]:
    with _conn() as conn:
        conn.execute("INSERT OR REPLACE INTO state(key,value) VALUES('mode',?)", (req.mode,))
        conn.execute("INSERT OR REPLACE INTO state(key,value) VALUES('error_rate',?)", (str(req.error_rate),))
        conn.execute("INSERT OR REPLACE INTO state(key,value) VALUES('latency_ms',?)", (str(req.latency_ms),))
        conn.execute("INSERT OR REPLACE INTO state(key,value) VALUES('bad_rows',?)", (str(req.bad_rows),))
        conn.commit()
    return {"status": "ok", **req.model_dump()}


def _maybe_fault() -> dict[str, Any]:
    st = get_state()
    mode = st.get("mode", "normal")
    latency_ms = int(st.get("latency_ms", "0") or 0)
    err_rate = float(st.get("error_rate", "0") or 0)
    return {"mode": mode, "latency_ms": latency_ms, "error_rate": err_rate, "bad_rows": int(st.get("bad_rows", "0") or 0)}


@app.get("/orders")
def orders(since: str | None = None, limit: int = Query(500, ge=1, le=5000)) -> Any:
    st = _maybe_fault()
    if st["latency_ms"] > 0:
        time.sleep(min(st["latency_ms"], 5000) / 1000.0)
    if st["mode"] == "http_500" or (st["error_rate"] > 0 and random.random() < st["error_rate"]):
        raise HTTPException(status_code=500, detail="simulated upstream failure")
    if st["mode"] == "auth_401":
        raise HTTPException(status_code=401, detail="source API credential expired or invalid")
    q = "SELECT * FROM orders"
    args: list[Any] = []
    if since:
        q += " WHERE updated_at >= ?"
        args.append(since)
    q += " ORDER BY updated_at DESC LIMIT ?"
    args.append(limit)
    with _conn() as conn:
        rows = conn.execute(q, args).fetchall()
    items = [dict(r) for r in rows]
    if st["mode"] == "bad_data":
        bad = int(st.get("bad_rows", 5))
        for i in range(min(bad, len(items))):
            items[i]["amount_cents"] = -999999 if i % 2 == 0 else None
            items[i]["customer_id"] = None if i % 3 == 0 else items[i]["customer_id"]
    if st["mode"] == "schema_drift":
        # Simulate contract change: rename amount_cents -> total_amount and add unexpected field
        for it in items:
            it["total_amount"] = it.pop("amount_cents")
            it["currency_code"] = it.pop("currency")
    return {"items": items, "count": len(items), "mode": st["mode"]}


@app.get("/customers")
def customers(limit: int = Query(500, ge=1, le=5000)) -> Any:
    st = _maybe_fault()
    if st["latency_ms"] > 0:
        time.sleep(min(st["latency_ms"], 5000) / 1000.0)
    if st["mode"] == "http_500" or (st["error_rate"] > 0 and random.random() < st["error_rate"]):
        raise HTTPException(status_code=500, detail="simulated upstream failure")
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM customers ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
    return {"items": [dict(r) for r in rows], "count": len(rows), "mode": st["mode"]}
