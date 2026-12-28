---
title: Reviewed Incident - Upstream Contract Rename
tags: schema_or_contract_change, source_api, raw_orders, schema, contract
reviewed: true
reviewed_by: platform-oncall
review_date: 2026-10-02
---

# Reviewed Incident: Upstream Contract Rename

## Summary
An upstream API deploy renamed a numeric amount field in the orders payload. Ingestion
succeeded, but downstream transformation failed on the missing column.

## Human-reviewed conclusion
Root cause family: schema/contract change. Corroborating evidence: an upstream deploy
change correlated with the first failure, and observed raw schema columns differed from
the expected column list while transformation code was unchanged.

## Lesson
Compare observed schema with expected columns and correlate deploys before blaming a
transformation SQL defect.
