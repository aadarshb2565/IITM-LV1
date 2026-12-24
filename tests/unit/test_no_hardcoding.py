from pathlib import Path

# The investigator engine must not contain scenario names, demo service-name incident rules,
# or injector-specific identifiers. Environment specifics belong in config/topology/knowledge.

FORBIDDEN = [
    # scenario / injector identifiers
    "schema_drift",
    "dbt_sql_error",
    "source_outage",
    "warehouse_lock",
    "freshness_staleness",
    "false_alarm_marker",
    "bad_data",
    "red_herring_then_dbt_error",
    "ambiguous_inconclusive",
    "daily_pipeline is broken",
    # demo environment names (must live in config/topology.yaml or knowledge docs)
    "daily_pipeline",
    "mart_orders_daily",
    "mart_customer_ltv",
    "stg_orders",
    "stg_customers",
    "raw.orders",
    "raw.customers",
    "source_api",
    "source-api",
    "airflow_scheduler",
    "airflow-scheduler",
    "dbt_runner",
    "dbt-runner",
    "postgres_warehouse",
    "serving_api",
    "serving-api",
    "fake-gcs",
    "fake_gcs",
]

SCAN_DIRS = [
    Path("services/investigator/investigator/engine"),
    Path("services/investigator/investigator/checks"),
    Path("services/investigator/investigator/llm"),
    Path("services/investigator/investigator/api"),
    Path("services/investigator/investigator/knowledge"),
]


def test_no_scenario_or_environment_hardcoding_in_investigator_code():
    offenders = []
    for d in SCAN_DIRS:
        for p in d.rglob("*.py"):
            text = p.read_text(encoding="utf-8").lower()
            for token in FORBIDDEN:
                if token.lower() in text:
                    offenders.append((str(p), token))
    assert offenders == [], f"Forbidden scenario/environment tokens found: {offenders}"
