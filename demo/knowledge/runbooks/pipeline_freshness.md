---
title: Pipeline Freshness Runbook
tags: pipeline_failure, airflow_scheduler, dbt_runner, mart_orders_daily, mart_customer_ltv, scheduling, freshness
---

# Pipeline Freshness Runbook

## Symptoms
A mart table's `updated_at` lags beyond the expected freshness window. Alerts may name a
table or an orchestration service. Freshness alone is a symptom, not a root cause.

## What to check (read-only)
1. Task run history for the owning DAG and task instances of the failed/skipped runs.
2. Error logs for the orchestrator and transformation runner.
3. Recent changes and code commits to transformation definitions.
4. Downstream dependency health and warehouse locks/contention.
5. Table freshness and row counts for upstream and downstream datasets.

## Common cause families
Orchestration paused or failed, transformation SQL/model defect, upstream source outage,
storage/object-landing failure, warehouse lock or saturation, bad source data causing
constraint failures. Distinguish them with evidence from at least two independent sources.

## Abstention criteria
If only a freshness delay is visible, with no task failure, no correlated change, no
error logs, and healthy dependencies, report `INCONCLUSIVE` and list missing evidence.
