from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from datetime import UTC, datetime

import psycopg
import requests

SOURCE_API_URL = os.environ.get("SOURCE_API_URL", "http://source-api:8101")
WAREHOUSE_DSN = os.environ.get("WAREHOUSE_DSN", "")
CHANGE_LOG_URL = os.environ.get("CHANGE_LOG_URL", "http://change-log:8103")
AIRFLOW_URL = os.environ.get("AIRFLOW_URL", "http://airflow-webserver:8080")
AIRFLOW_USER = os.environ.get("AIRFLOW_USER", "admin")
AIRFLOW_PASSWORD = os.environ.get("AIRFLOW_PASSWORD", "admin")
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
PIPELINE_REPO_DIR = os.environ.get("PIPELINE_REPO_DIR", "/opt/pipeline_repo")
DBT_PROJECT_DIR = os.environ.get("DBT_PROJECT_DIR", "/opt/dbt")


GOOD_STG_SQL = """select
  order_id,
  customer_id,
  status,
  amount_cents,
  currency,
  event_ts,
  updated_at
from raw.orders
where order_id is not null
"""

BAD_STG_SQL = """select
  order_id,
  customer_id,
  status,
  amount_cents,
  currency,
  event_ts,
  updated_at,
  nonexistent_column -- injected defect
from raw.orders
where order_id is not null
"""


def _git_repo_commit(message: str) -> str | None:
    """Commit staged changes in the mounted pipeline repo; idempotent when already clean.

    Returns None only when the mounted directory is not a git repo. Any real commit
    failure is raised so reset/inject cannot silently continue with a stale HEAD.
    """
    if not os.path.isdir(os.path.join(PIPELINE_REPO_DIR, ".git")):
        return None

    def g(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", f"safe.directory={PIPELINE_REPO_DIR}", "-C", PIPELINE_REPO_DIR, *args],
            check=True, capture_output=True, text=True, timeout=15,
        )

    g("add", "-A")
    staged = g("status", "--porcelain")
    if not staged.stdout.strip():
        # Already clean (e.g. reset run twice in a row): no commit needed.
        return g("rev-parse", "--short", "HEAD").stdout.strip()
    try:
        g("commit", "-q", "-m", message)
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or e.stdout or "").strip()
        raise RuntimeError(f"pipeline repo commit failed ({message}): {detail}") from e
    return g("rev-parse", "--short", "HEAD").stdout.strip()


def _post_change(component: str, change_type: str, summary: str, details: dict | None = None) -> None:
    payload = {
        "timestamp": datetime.now(UTC).isoformat(),
        "source": "injector",
        "component": component,
        "change_type": change_type,
        "summary": summary,
        "details": details or {},
        "actor": "operator-sim",
    }
    r = requests.post(f"{CHANGE_LOG_URL}/changes", json=payload, timeout=10)
    r.raise_for_status()


def _airflow_pause(dag_id: str, is_paused: bool) -> None:
    r = requests.patch(f"{AIRFLOW_URL}/api/v1/dags/{dag_id}", json={"is_paused": is_paused}, auth=(AIRFLOW_USER, AIRFLOW_PASSWORD), timeout=10)
    if r.status_code >= 400:
        print(f"airflow pause failed: {r.status_code} {r.text[:200]}")


def _trigger_dag(dag_id: str = "daily_pipeline", wait: bool = False, timeout_s: int = 180) -> None:
    try:
        r = requests.post(
            f"{AIRFLOW_URL}/api/v1/dags/{dag_id}/dagRuns",
            auth=(AIRFLOW_USER, AIRFLOW_PASSWORD),
            headers={"Content-Type": "application/json"},
            json={},
            timeout=15,
        )
        if r.status_code >= 400:
            print(f"DAG trigger failed: {r.status_code} {r.text[:200]}")
            return
        run_id = r.json().get("dag_run_id")
    except Exception as e:
        print(f"DAG trigger skipped: {e}")
        return
    if not wait or not run_id:
        return
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            st = requests.get(
                f"{AIRFLOW_URL}/api/v1/dags/{dag_id}/dagRuns/{run_id}",
                auth=(AIRFLOW_USER, AIRFLOW_PASSWORD), timeout=10,
            ).json().get("state")
            if st in {"success", "failed"}:
                return
        except Exception:
            pass
        time.sleep(3)
    print("warning: DAG run did not finish within wait window")


def _wait_for(expr: str, timeout_s: int = 120) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = requests.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": expr}, timeout=10)
            if r.ok:
                data = r.json().get("data", {}).get("result", [])
                if data:
                    return True
        except Exception:
            pass
        time.sleep(5)
    return False


def reset() -> None:
    print("Resetting demo state...")
    # source api normal
    requests.post(f"{SOURCE_API_URL}/control/mode", json={"mode": "normal", "error_rate": 0.0, "latency_ms": 0, "bad_rows": 0}, timeout=10).raise_for_status()
    # dbt model restore (stg_orders) in both live dbt project and pipeline git repo
    stg = os.path.join(DBT_PROJECT_DIR, "models/staging/stg_orders.sql")
    with open(stg, "w", encoding="utf-8") as f:
        f.write(GOOD_STG_SQL)
    repo_stg = os.path.join(PIPELINE_REPO_DIR, "dbt/models/staging/stg_orders.sql")
    if os.path.isfile(repo_stg):
        with open(repo_stg, "w", encoding="utf-8") as f:
            f.write(GOOD_STG_SQL)
        _git_repo_commit("Restore baseline staging order projection")
    # warehouse reset bad rows / constraints
    with psycopg.connect(WAREHOUSE_DSN) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("UPDATE raw.orders SET amount_cents = ABS(amount_cents) WHERE amount_cents < 0")
            cur.execute("UPDATE raw.orders SET customer_id = COALESCE(customer_id, 'C0001')")
            cur.execute("DELETE FROM ops.pipeline_runs WHERE status='failed_injected'")
            cur.execute("UPDATE marts.mart_orders_daily SET updated_at = NOW() WHERE updated_at < NOW() - INTERVAL '5 minutes'")
            cur.execute("UPDATE marts.mart_customer_ltv SET updated_at = NOW() WHERE updated_at < NOW() - INTERVAL '5 minutes'")
    # unpause dag and trigger a recovery run so dbt rebuilds marts from restored models
    _airflow_pause("daily_pipeline", False)
    _trigger_dag(wait=True)
    _post_change("platform", "reset", "Reset demo platform to healthy baseline", {"source_api": "normal", "dbt": "restored"})
    print("Reset complete; recovery DAG run finished.")


def inject_schema_drift() -> None:
    requests.post(f"{SOURCE_API_URL}/control/mode", json={"mode": "schema_drift"}, timeout=10).raise_for_status()
    _post_change("source_api", "deploy", "Updated source API payload contract for orders endpoint", {"component": "source_api", "field": "amount_cents->total_amount"})
    _airflow_pause("daily_pipeline", False)
    _trigger_dag()
    print("Injected schema/contract drift at source API.")


def inject_source_outage() -> None:
    requests.post(f"{SOURCE_API_URL}/control/mode", json={"mode": "http_500", "error_rate": 1.0}, timeout=10).raise_for_status()
    _post_change("source_api", "config", "Source API error simulation enabled", {"mode": "http_500"})
    _airflow_pause("daily_pipeline", False)
    _trigger_dag()
    print("Injected source API outage / 500 errors.")


def inject_bad_data() -> None:
    requests.post(f"{SOURCE_API_URL}/control/mode", json={"mode": "bad_data", "bad_rows": 25}, timeout=10).raise_for_status()
    _post_change("source_api", "data", "Upstream produced anomalous order records", {"bad_rows": 25})
    _airflow_pause("daily_pipeline", False)
    _trigger_dag()
    print("Injected bad source data mode.")


def inject_dbt_sql_error() -> None:
    stg = os.path.join(DBT_PROJECT_DIR, "models/staging/stg_orders.sql")
    with open(stg, "w", encoding="utf-8") as f:
        f.write(BAD_STG_SQL)
    repo_stg = os.path.join(PIPELINE_REPO_DIR, "dbt/models/staging/stg_orders.sql")
    sha = None
    if os.path.isfile(repo_stg):
        with open(repo_stg, "w", encoding="utf-8") as f:
            f.write(BAD_STG_SQL)
        sha = _git_repo_commit("Adjust staging order projection")
    details: dict[str, str] = {"file": "models/staging/stg_orders.sql"}
    if sha:
        details["sha"] = sha
    _post_change("dbt_runner", "commit", "Adjusted staging order projection", details)
    _airflow_pause("daily_pipeline", False)
    _trigger_dag()
    print("Injected dbt SQL/transformation defect.")


def inject_warehouse_connection_issue() -> None:
    # Simulate by revoking connect temporarily? risky. Instead pause warehouse network via toxiproxy is not wired;
    # use a config-level failure by changing airflow connection env is not easy. Simulate auth/connectivity by locking role.
    with psycopg.connect(WAREHOUSE_DSN) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("ALTER ROLE investigator_ro NOLOGIN")  # harmless to investigator; but not the failure we want.
    print("Not used; use inject_warehouse_lock instead")


def inject_warehouse_lock() -> None:
    # Simulate saturation/locking by holding a long transaction blocking writes.
    conn = psycopg.connect(WAREHOUSE_DSN)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("BEGIN; LOCK TABLE raw.orders IN ACCESS EXCLUSIVE MODE;")
    _post_change("postgres_warehouse", "maintenance", "Manual maintenance lock applied on raw.orders", {"lock": "ACCESS EXCLUSIVE", "table": "raw.orders"})
    print("Holding ACCESS EXCLUSIVE lock on raw.orders for 120s to simulate contention...")
    time.sleep(120)
    cur.execute("ROLLBACK;")
    cur.close()
    conn.close()
    print("Released lock.")


def inject_dag_pause() -> None:
    _airflow_pause("daily_pipeline", True)
    _post_change("airflow_scheduler", "config", "Paused daily_pipeline for maintenance window", {"dag_id": "daily_pipeline", "paused": True})
    print("Injected pipeline pause (scheduler/config change).")


def inject_freshness_staleness() -> None:
    # Make marts stale by setting updated_at far in past and pausing DAG.
    with psycopg.connect(WAREHOUSE_DSN) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("UPDATE marts.mart_orders_daily SET updated_at = NOW() - INTERVAL '3 hours'")
            cur.execute("UPDATE marts.mart_customer_ltv SET updated_at = NOW() - INTERVAL '3 hours'")
    _airflow_pause("daily_pipeline", True)
    _post_change("airflow_scheduler", "config", "Paused daily_pipeline after maintenance", {"dag_id": "daily_pipeline"})
    print("Injected stale marts + paused pipeline.")


def _transient_freshness_blip(seconds: int = 45) -> None:
    """Briefly breach the soft freshness threshold so a transient alert fires and resolves."""
    _airflow_pause("daily_pipeline", True)
    try:
        with psycopg.connect(WAREHOUSE_DSN) as conn:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("UPDATE marts.mart_orders_daily SET updated_at = NOW() - INTERVAL '70 minutes'")
        time.sleep(seconds)
        with psycopg.connect(WAREHOUSE_DSN) as conn:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("UPDATE marts.mart_orders_daily SET updated_at = NOW()")
    finally:
        _airflow_pause("daily_pipeline", False)


def inject_false_alarm_spike() -> None:
    # transient metric blip without actual pipeline failure: a short-lived freshness breach then recovery.
    _post_change("serving_api", "note", "Routine healthcheck probe retried", {"note": "transient probe retry"})
    _transient_freshness_blip(30)
    print("Injected transient freshness blip then recovered (false-alarm candidate).")


def inject_false_alarm_config_touch() -> None:
    # harmless config touch + transient soft alert, no real failure
    _post_change("airflow_scheduler", "config", "Adjusted DAG metadata comment", {"field": "description", "no_runtime_impact": True})
    _transient_freshness_blip(30)
    print("Injected harmless config metadata change + transient alert (false-alarm candidate).")


def inject_red_herring_then_real_fault() -> None:
    # harmless change + commit just before real fault
    _post_change("serving_api", "deploy", "Updated serving API README label", {"harmless": True})
    repo_readme = os.path.join(PIPELINE_REPO_DIR, "docs/README.md")
    if os.path.isfile(repo_readme):
        with open(repo_readme, "a", encoding="utf-8") as f:
            f.write("\n## Documentation touch\n- Cosmetic label update.\n")
        _git_repo_commit("Update documentation label (cosmetic)")
    time.sleep(2)
    inject_dbt_sql_error()
    print("Injected harmless change followed by real transformation failure (red herring case).")


def inject_storage_unavailable() -> None:
    # Simulate object store unavailability via toxiproxy (local GCP-like storage fault simulation).
    # Create proxy for fake-gcs if missing, then disable it.
    try:
        requests.post(f"{os.environ.get('TOXIPROXY_URL','http://toxiproxy:8474')}/proxies", json={
            "name": "fake_gcs", "listen": "0.0.0.0:4444", "upstream": "fake-gcs:4443", "enabled": False
        }, timeout=10)
    except Exception:
        # maybe exists; try to disable
        try:
            requests.post(f"{os.environ.get('TOXIPROXY_URL','http://toxiproxy:8474')}/proxies/fake_gcs", json={"enabled": False}, timeout=10)
        except Exception:
            pass
    _post_change("landing_zone", "config", "Object storage endpoint changed during maintenance", {"endpoint": "proxy", "simulated": "local_gcs_equivalent"})
    _airflow_pause("daily_pipeline", False)
    _trigger_dag()
    print("Injected object storage unavailability simulation (local GCS-like fault).")


def inject_inconclusive() -> None:
    # Create ambiguous symptom: persistent freshness delay but no logs/changes/task failures.
    _airflow_pause("daily_pipeline", True)
    with psycopg.connect(WAREHOUSE_DSN) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("UPDATE marts.mart_orders_daily SET updated_at = NOW() - INTERVAL '65 minutes'")
    # no change record, no task failure, no clear error logs
    print("Injected ambiguous freshness delay with no supporting causal evidence (inconclusive candidate).")


def inject_source_api_credential() -> None:
    # Expired source-API credential: source API returns 401, ingestion breaks, but there is
    # no recent code/commit change to revert. The correct fix is a manual credential rotation
    # (human-only, protected area), not a code revert.
    requests.post(f"{SOURCE_API_URL}/control/mode", json={"mode": "auth_401"}, timeout=10).raise_for_status()
    _post_change("source_api", "config", "Source API credential expired; ingestion returns 401", {
        "component": "source_api",
        "mode": "auth_401",
        "fix": "manual credential rotation (human-only, protected area)",
    })
    _airflow_pause("daily_pipeline", False)
    _trigger_dag()
    print("Injected expired source-API credential (auth 401); fix is manual credential rotation, not a revert.")


SCENARIOS = {
    "reset": reset,
    "schema_drift": inject_schema_drift,
    "source_outage": inject_source_outage,
    "bad_data": inject_bad_data,
    "dbt_sql_error": inject_dbt_sql_error,
    "source_api_credential": inject_source_api_credential,
    "warehouse_lock": inject_warehouse_lock,
    "dag_pause": inject_dag_pause,
    "freshness_staleness": inject_freshness_staleness,
    "false_alarm_metric_blip": inject_false_alarm_spike,
    "false_alarm_config_touch": inject_false_alarm_config_touch,
    "red_herring_then_dbt_error": inject_red_herring_then_real_fault,
    "storage_unavailable": inject_storage_unavailable,
    "ambiguous_inconclusive": inject_inconclusive,
}


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_inj = sub.add_parser("inject")
    p_inj.add_argument("--scenario", required=True, choices=sorted(SCENARIOS.keys()))
    sub.add_parser("reset")
    sub.add_parser("list")
    args = parser.parse_args()
    if args.cmd == "list":
        print(json.dumps(sorted(SCENARIOS.keys()), indent=2))
        return
    if args.cmd == "reset":
        reset()
        return
    if args.cmd == "inject":
        SCENARIOS[args.scenario]()
        return


if __name__ == "__main__":
    main()
