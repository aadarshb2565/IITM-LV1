---
title: Reviewed Incident - Stale Mart After Scheduling Pause
tags: pipeline_failure, airflow_scheduler, mart_orders_daily, scheduling, pause
reviewed: true
reviewed_by: platform-oncall
review_date: 2026-09-14
---

# Reviewed Incident: Stale Mart After Scheduling Pause

## Summary
A scheduled pipeline was paused for maintenance; downstream mart freshness breached while
all upstream datasets and services stayed healthy.

## Human-reviewed conclusion
Root cause family: orchestration stall. Corroborating evidence in the review: task run
history showed paused/skipped runs, change log recorded a maintenance config change, and
no transformation or upstream error logs were present.

## Lesson
A freshness alert with a DAG pause change and no transformation errors is an orchestration
stall, not a SQL defect.
