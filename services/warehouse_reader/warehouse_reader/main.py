from __future__ import annotations

import os
import re
from typing import Any

import psycopg
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Warehouse Reader", version="0.1.0")

DSN = os.environ.get("WAREHOUSE_DSN", "")
QUERY_TIMEOUT_MS = int(os.environ.get("QUERY_TIMEOUT_MS", "5000"))
MAX_ROWS = int(os.environ.get("MAX_ROWS", "200"))

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class QueryRequest(BaseModel):
    template: str
    params: dict[str, Any] = Field(default_factory=dict)


TEMPLATES: dict[str, str] = {
    "table_freshness": """
        SELECT MAX({ts_col}) AS max_ts,
               EXTRACT(EPOCH FROM (NOW() - MAX({ts_col}))) / 60.0 AS age_minutes,
               COUNT(*) AS row_count
        FROM {schema}.{table}
    """,
    "row_count": "SELECT COUNT(*) AS row_count FROM {schema}.{table}",
    "null_rate": """
        SELECT
          COUNT(*) AS row_count,
          SUM(CASE WHEN {column} IS NULL THEN 1 ELSE 0 END) AS null_count,
          CASE WHEN COUNT(*) = 0 THEN 0
               ELSE SUM(CASE WHEN {column} IS NULL THEN 1 ELSE 0 END)::float / COUNT(*) END AS null_rate
        FROM {schema}.{table}
    """,
    "distinct_count": "SELECT COUNT(DISTINCT {column}) AS distinct_count, COUNT(*) AS row_count FROM {schema}.{table}",
    "recent_rows_sample": "SELECT * FROM {schema}.{table} ORDER BY {order_col} DESC LIMIT %s",
    "schema_columns": """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s
        ORDER BY ordinal_position
    """,
    "table_stats": """
        SELECT
          COUNT(*) AS row_count,
          MIN({ts_col}) AS min_ts,
          MAX({ts_col}) AS max_ts
        FROM {schema}.{table}
    """,
}


def _ident(name: str, label: str) -> str:
    if not IDENT_RE.match(name or ""):
        raise BadIdentifier(label)
    return name


class BadIdentifier(ValueError):
    def __init__(self, label: str):
        super().__init__(f"invalid {label}")
        self.label = label


def _qualified_table(params: dict[str, Any]) -> tuple[str, str]:
    schema = _ident(str(params.get("schema", "")), "schema")
    table = _ident(str(params.get("table", "")), "table")
    return schema, table


def _safe_select(cur: psycopg.Cursor[Any], sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    # Enforce read-only transaction and timeout at session/statement level.
    cur.execute("BEGIN READ ONLY")
    cur.execute(f"SET LOCAL statement_timeout = {QUERY_TIMEOUT_MS}")
    cur.execute(sql, args)
    cols = [d.name for d in cur.description] if cur.description else []
    rows = cur.fetchall()
    out = []
    for row in rows[:MAX_ROWS]:
        item = {}
        for k, v in zip(cols, row, strict=False):
            item[k] = _mask_value(k, v)
        out.append(item)
    cur.execute("ROLLBACK")  # end read-only tx cleanly
    return out


SENSITIVE_COL_MARKERS = ("email", "phone", "address", "name", "ssn", "card", "token", "secret", "password")


def _mask_value(column: str, value: Any) -> Any:
    if value is None:
        return None
    # Metadata columns (information_schema) are schema names, not personal data.
    if column.lower() in {"column_name", "table_name", "table_schema", "data_type", "is_nullable"}:
        return value
    col = column.lower()
    if any(m in col for m in SENSITIVE_COL_MARKERS):
        s = str(value)
        if "@" in s:
            user, _, domain = s.partition("@")
            return (user[:1] + "***@" + domain) if user else "[REDACTED_EMAIL]"
        if len(s) <= 4:
            return "[REDACTED]"
        return s[:2] + "***" + s[-2:]
    # avoid leaking very long free-text blobs
    if isinstance(value, str) and len(value) > 500:
        return value[:500] + "...[truncated]"
    return value


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/query")
async def query(body: QueryRequest) -> dict[str, Any]:
    if body.template not in TEMPLATES:
        raise HTTPException(status_code=400, detail="unknown template")
    if not DSN:
        raise HTTPException(status_code=500, detail="WAREHOUSE_DSN not configured")
    params = body.params or {}

    try:
        # Validate identifiers before opening a DB connection.
        if body.template == "schema_columns":
            schema, table = _qualified_table(params)
            query_kind: tuple[str, str, tuple[object, ...]] = ("fixed", TEMPLATES[body.template], (schema, table))
        elif body.template == "recent_rows_sample":
            schema, table = _qualified_table(params)
            order_col = _ident(str(params.get("order_column", "updated_at")), "order_column")
            limit = int(params.get("limit", 20))
            limit = max(1, min(limit, min(MAX_ROWS, 50)))
            sql = TEMPLATES[body.template].format(schema=schema, table=table, order_col=order_col)
            query_kind = ("fixed", sql, (limit,))
        elif body.template in {"row_count"}:
            schema, table = _qualified_table(params)
            sql = TEMPLATES[body.template].format(schema=schema, table=table)
            query_kind = ("fixed", sql, ())
        elif body.template in {"null_rate", "distinct_count"}:
            schema, table = _qualified_table(params)
            column = _ident(str(params.get("column", "")), "column")
            sql = TEMPLATES[body.template].format(schema=schema, table=table, column=column)
            query_kind = ("fixed", sql, ())
        elif body.template in {"table_freshness", "table_stats"}:
            schema, table = _qualified_table(params)
            ts_col = _ident(str(params.get("timestamp_column", "updated_at")), "timestamp_column")
            sql = TEMPLATES[body.template].format(schema=schema, table=table, ts_col=ts_col)
            query_kind = ("fixed", sql, ())
        else:
            raise HTTPException(status_code=400, detail="unsupported template")

        with psycopg.connect(DSN, autocommit=False) as conn:
            with conn.cursor() as cur:
                _, sql, args = query_kind
                rows = _safe_select(cur, sql, args)
    except HTTPException:
        raise
    except BadIdentifier as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        # Do not leak connection details.
        raise HTTPException(status_code=400, detail=f"query_failed: {type(e).__name__}") from e

    return {
        "template": body.template,
        "row_count": len(rows),
        "rows": rows,
        "redaction": {"applied": True, "max_rows": MAX_ROWS},
    }
