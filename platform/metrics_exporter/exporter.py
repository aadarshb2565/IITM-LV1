from __future__ import annotations

import os
import time

import psycopg
from prometheus_client import Gauge, start_http_server

DSN = os.environ.get("WAREHOUSE_DSN", "")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "15"))

freshness_g = Gauge("pipeline_mart_freshness_minutes", "Minutes since mart last update", ["table"])
rowcount_g = Gauge("pipeline_table_row_count", "Row count", ["table"])
null_rate_g = Gauge("pipeline_null_rate", "Null rate for monitored column", ["table", "column"])


def query_one(cur, sql):
    cur.execute(sql)
    return cur.fetchone()


def collect():
    if not DSN:
        return
    with psycopg.connect(DSN) as conn:
        with conn.cursor() as cur:
            for schema, table, ts_col in [("marts", "mart_orders_daily", "updated_at"), ("marts", "mart_customer_ltv", "updated_at"), ("raw", "orders", "updated_at")]:
                name = f"{schema}.{table}"
                try:
                    row = query_one(cur, f"SELECT EXTRACT(EPOCH FROM (NOW() - MAX({ts_col}))) / 60.0, COUNT(*) FROM {schema}.{table}")
                    age = float(row[0]) if row and row[0] is not None else 9999.0
                    cnt = float(row[1]) if row and row[1] is not None else 0.0
                    freshness_g.labels(table=name).set(age)
                    rowcount_g.labels(table=name).set(cnt)
                except Exception:
                    freshness_g.labels(table=name).set(9999.0)
            # null rate monitor
            try:
                row = query_one(cur, "SELECT CASE WHEN COUNT(*)=0 THEN 0 ELSE SUM(CASE WHEN customer_id IS NULL THEN 1 ELSE 0 END)::float/COUNT(*) END FROM raw.orders")
                null_rate_g.labels(table="raw.orders", column="customer_id").set(float(row[0] or 0.0))
            except Exception:
                pass


def main():
    start_http_server(9108)
    while True:
        try:
            collect()
        except Exception:
            pass
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
