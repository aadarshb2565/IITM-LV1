from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

import requests
from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.providers.postgres.hooks.postgres import PostgresHook
from airflow.operators.bash import BashOperator

SOURCE_API_URL = os.environ.get("SOURCE_API_URL", "http://source-api:8101")
LANDING_BUCKET = os.environ.get("LANDING_BUCKET", "landing")
FAKE_GCS_ENDPOINT = os.environ.get("FAKE_GCS_ENDPOINT", "http://fake-gcs:4443")
DBT_PROJECT_DIR = os.environ.get("DBT_PROJECT_DIR", "/opt/dbt")
DBT_PROFILES_DIR = os.environ.get("DBT_PROFILES_DIR", "/opt/dbt")


def _ensure_bucket() -> None:
    # fake-gcs-server does not create buckets automatically; idempotent create on first use.
    r = requests.post(
        f"{FAKE_GCS_ENDPOINT}/storage/v1/b",
        json={"name": LANDING_BUCKET},
        timeout=10,
    )
    if r.status_code not in (200, 201, 409):
        r.raise_for_status()


def _gcs_put(object_name: str, data: bytes) -> None:
    _ensure_bucket()
    # fake-gcs-server JSON upload API
    url = f"{FAKE_GCS_ENDPOINT}/upload/storage/v1/b/{LANDING_BUCKET}/o"
    params = {"uploadType": "media", "name": object_name}
    r = requests.post(url, params=params, data=data, timeout=20)
    r.raise_for_status()


def extract_orders(**context):
    logical = context["ds_nodash"]
    r = requests.get(f"{SOURCE_API_URL}/orders", timeout=30)
    r.raise_for_status()
    payload = r.json()
    _gcs_put(f"orders/orders_{logical}.json", json.dumps(payload).encode("utf-8"))
    return {"count": payload.get("count", 0), "object": f"orders/orders_{logical}.json"}


def extract_customers(**context):
    logical = context["ds_nodash"]
    r = requests.get(f"{SOURCE_API_URL}/customers", timeout=30)
    r.raise_for_status()
    payload = r.json()
    _gcs_put(f"customers/customers_{logical}.json", json.dumps(payload).encode("utf-8"))
    return {"count": payload.get("count", 0), "object": f"customers/customers_{logical}.json"}


def load_raw_orders(**context):
    # read latest object from landing via list
    resp = requests.get(f"{FAKE_GCS_ENDPOINT}/storage/v1/b/{LANDING_BUCKET}/o", params={"prefix": "orders/"}, timeout=20)
    resp.raise_for_status()
    items = resp.json().get("items", [])
    if not items:
        raise RuntimeError("No orders files found in landing zone")
    latest = sorted(items, key=lambda x: x.get("updated", ""))[-1]["name"]
    obj = requests.get(f"{FAKE_GCS_ENDPOINT}/storage/v1/b/{LANDING_BUCKET}/o/{latest.replace('/', '%2F')}", params={"alt": "media"}, timeout=30)
    obj.raise_for_status()
    payload = obj.json()
    rows = payload.get("items", [])
    hook = PostgresHook(postgres_conn_id="warehouse")
    conn = hook.get_conn()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("TRUNCATE TABLE raw.orders")
        for row in rows:
            cur.execute(
                """
                INSERT INTO raw.orders(order_id, customer_id, status, amount_cents, currency, event_ts, updated_at, source_file)
                VALUES (%s,%s,%s,%s,%s,%s,NOW(),%s)
                ON CONFLICT (order_id) DO UPDATE SET
                  customer_id=EXCLUDED.customer_id, status=EXCLUDED.status, amount_cents=EXCLUDED.amount_cents,
                  currency=EXCLUDED.currency, event_ts=EXCLUDED.event_ts, updated_at=NOW(), source_file=EXCLUDED.source_file
                """,
                (row["order_id"], row["customer_id"], row["status"], row["amount_cents"], row.get("currency","USD"), row["event_ts"], latest),
            )
    return {"rows": len(rows), "source_file": latest}


def load_raw_customers(**context):
    resp = requests.get(f"{FAKE_GCS_ENDPOINT}/storage/v1/b/{LANDING_BUCKET}/o", params={"prefix": "customers/"}, timeout=20)
    resp.raise_for_status()
    items = resp.json().get("items", [])
    if not items:
        raise RuntimeError("No customer files found in landing zone")
    latest = sorted(items, key=lambda x: x.get("updated", ""))[-1]["name"]
    obj = requests.get(f"{FAKE_GCS_ENDPOINT}/storage/v1/b/{LANDING_BUCKET}/o/{latest.replace('/', '%2F')}", params={"alt": "media"}, timeout=30)
    obj.raise_for_status()
    payload = obj.json()
    rows = payload.get("items", [])
    hook = PostgresHook(postgres_conn_id="warehouse")
    conn = hook.get_conn()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("TRUNCATE TABLE raw.customers")
        for row in rows:
            cur.execute(
                """
                INSERT INTO raw.customers(customer_id, email, segment, country, created_at, updated_at, source_file)
                VALUES (%s,%s,%s,%s,%s,NOW(),%s)
                ON CONFLICT (customer_id) DO UPDATE SET
                  email=EXCLUDED.email, segment=EXCLUDED.segment, country=EXCLUDED.country,
                  created_at=EXCLUDED.created_at, updated_at=NOW(), source_file=EXCLUDED.source_file
                """,
                (row["customer_id"], row.get("email"), row.get("segment"), row.get("country"), row["created_at"], latest),
            )
    return {"rows": len(rows), "source_file": latest}


def publish_metrics(**context):
    # Push simple freshness/quality metrics to Prometheus pushgateway-like endpoint is not available;
    # instead write a row to ops.pipeline_runs and let a metrics exporter read from DB (or use node exporter textfile in real setups).
    hook = PostgresHook(postgres_conn_id="warehouse")
    conn = hook.get_conn()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM marts.mart_orders_daily")
        mart_count = cur.fetchone()[0]
        cur.execute("SELECT EXTRACT(EPOCH FROM (NOW() - MAX(updated_at))) / 60.0 FROM marts.mart_orders_daily")
        freshness = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO ops.pipeline_runs(run_id, dag_id, status, started_at, ended_at, details) VALUES (%s,%s,%s,NOW(),NOW(),%s::jsonb) "
            "ON CONFLICT (run_id) DO UPDATE SET status=EXCLUDED.status, ended_at=NOW(), details=EXCLUDED.details",
            (context["run_id"], "daily_pipeline", "success", json.dumps({"mart_rows": mart_count, "freshness_minutes": float(freshness) if freshness is not None else None})),
        )
    return {"mart_rows": mart_count, "freshness_minutes": float(freshness) if freshness is not None else None}


default_args = {"owner": "data-eng", "retries": 1, "retry_delay": timedelta(minutes=1)}

with DAG(
    dag_id="daily_pipeline",
    default_args=default_args,
    start_date=datetime(2026, 1, 1),
    schedule="*/10 * * * *",
    catchup=False,
    max_active_runs=1,
    tags=["platform", "ingestion", "dbt"],
) as dag:
    t_extract_orders = PythonOperator(task_id="extract_orders", python_callable=extract_orders)
    t_extract_customers = PythonOperator(task_id="extract_customers", python_callable=extract_customers)
    t_load_orders = PythonOperator(task_id="load_raw_orders", python_callable=load_raw_orders)
    t_load_customers = PythonOperator(task_id="load_raw_customers", python_callable=load_raw_customers)
    t_dbt = BashOperator(
        task_id="dbt_run",
        bash_command=(
            f"cd {DBT_PROJECT_DIR} && dbt run --profiles-dir {DBT_PROFILES_DIR} --project-dir {DBT_PROJECT_DIR} "
            "--log-path /opt/airflow/logs/dbt --target-path /opt/airflow/dbt_target"
        ),
    )
    t_metrics = PythonOperator(task_id="publish_metrics", python_callable=publish_metrics)

    [t_extract_orders, t_extract_customers] >> t_load_orders
    t_load_orders >> t_load_customers >> t_dbt >> t_metrics
