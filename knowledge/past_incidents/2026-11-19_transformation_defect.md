---
title: Reviewed Incident - Transformation Projection Defect
tags: sql_or_transformation_error, dbt_runner, stg_orders, transformation, sql, commit
reviewed: true
reviewed_by: platform-oncall
review_date: 2026-11-19
---

# Reviewed Incident: Transformation Projection Defect

## Summary
A commit to a staging transformation added a nonexistent column to the SELECT projection.
The model failed with a database error and downstream marts were skipped.

## Human-reviewed conclusion
Root cause family: transformation SQL/code defect. Corroborating evidence: error log
naming the missing column and model, a recent code commit touching that model, and no
change in the upstream raw table schema.

## Lesson
When an error log names a missing column and a recent code commit touches the failing
model while upstream schema is unchanged, prefer the transformation-defect hypothesis.
