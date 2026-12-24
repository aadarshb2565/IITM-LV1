---
title: Upstream API and Ingestion Errors
tags: source_api, api_failure_rate_limit_or_dependency, bad_source_data, landing_zone, http, ingestion
---

# Upstream API and Ingestion Errors

## Symptoms
Ingestion tasks fail or load anomalous records. Upstream API may return 5xx/rate-limit
responses, change its payload contract, or emit invalid field values.

## What to check (read-only)
1. `up{job=...}` and error-rate metrics for the upstream service.
2. Error log lines for the upstream and ingestion services.
3. Change-log entries for deploys/config/data-mode changes.
4. Row counts, null rates, and schema columns of landing/raw tables.
5. Object-storage availability signals and storage object listings.

## Distinguishing failure families
- HTTP 5xx from upstream => API/dependency failure.
- Payload field rename => schema/contract change.
- Rows present but invalid values => bad source data.
- Object store errors => storage/landing zone failure.

## Abstention criteria
If upstream metrics and logs are healthy and only a downstream freshness symptom is seen,
gather more evidence before claiming an upstream cause.
