from __future__ import annotations

import os
from typing import Any

import psycopg
from fastapi import FastAPI, HTTPException

app = FastAPI(title="Serving API", version="0.1.0")
DSN = os.environ.get("WAREHOUSE_DSN", "")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics/summary")
def summary() -> dict[str, Any]:
    if not DSN:
        raise HTTPException(status_code=500, detail="no dsn")
    try:
        with psycopg.connect(DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COALESCE(SUM(order_count),0), COALESCE(SUM(gross_amount_cents),0), MAX(day) FROM marts.mart_orders_daily")
                row = cur.fetchone()
                return {
                    "total_orders": int(row[0] or 0),
                    "gross_amount_cents": int(row[1] or 0),
                    "latest_day": str(row[2]) if row and row[2] else None,
                }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"warehouse unavailable: {type(e).__name__}") from e


@app.get("/orders/daily")
def orders_daily(limit: int = 30) -> dict[str, Any]:
    if not DSN:
        raise HTTPException(status_code=500, detail="no dsn")
    with psycopg.connect(DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT day, order_count, gross_amount_cents, updated_at FROM marts.mart_orders_daily ORDER BY day DESC LIMIT %s",
                (max(1, min(limit, 365)),),
            )
            rows = cur.fetchall()
    return {
        "items": [
            {"day": str(r[0]), "order_count": r[1], "gross_amount_cents": r[2], "updated_at": r[3].isoformat() if r[3] else None}
            for r in rows
        ]
    }
