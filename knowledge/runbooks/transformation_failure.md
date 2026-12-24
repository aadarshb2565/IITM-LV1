---
title: Transformation Failure Runbook
tags: sql_or_transformation_error, dbt_runner, airflow_scheduler, stg_orders, transformation, sql, schema
---

# Transformation Failure Runbook

## Symptoms
A transformation task fails during model compilation or execution; downstream marts are
skipped or stale. Logs typically contain a database error naming a missing column or
invalid expression.

## What to check (read-only)
1. Error log lines from the transformation/orchestrator service, including SQL state and model name.
2. Recent commits to transformation definitions (which file changed and which lines were added).
3. Change-log entries correlated with the failure window.
4. Observed schema of the affected table (to tell a code defect from a real schema drift).
5. Task run history to see when failures started and which tasks succeeded.

## Distinguishing code defect vs schema drift
- A newly added column reference that does not exist in an unchanged upstream table points
  to a transformation code defect.
- An upstream payload/column rename with no code change points to a schema/contract change.

## Abstention criteria
If logs are unavailable and no correlated code/change signal exists, do not guess between
code defect and schema drift; abstain.
