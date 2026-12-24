# Third-Party Components (runtime/images/tools)

This project uses third-party open-source software. Verify licenses before redistribution/publication.

## Runtime/container images
- PostgreSQL (`postgres:16.4-alpine`) — PostgreSQL License
- Apache Airflow (`apache/airflow:2.9.3-python3.11`) — Apache-2.0
- Prometheus (`prom/prometheus:v2.54.1`) — Apache-2.0
- Alertmanager (`prom/alertmanager:v0.27.0`) — Apache-2.0
- Loki (`grafana/loki:3.1.1`) — AGPL-3.0 (container image; used unmodified)
- Grafana (`grafana/grafana:11.2.0`) — AGPL-3.0 (container image; used unmodified)
- Grafana Alloy (`grafana/alloy:v1.3.1`) — Apache-2.0
- prom/statsd-exporter (`v0.27.1`) — Apache-2.0
- postgres-exporter (`v0.15.0`) — Apache-2.0
- node-exporter (`v1.8.2`) — Apache-2.0
- fake-gcs-server (`fsouza/fake-gcs-server:1.49.3`) — BSD-2-Clause
- toxiproxy (`ghcr.io/shopify/toxiproxy:2.9.0`) — MIT

## Python libraries (declared)
- FastAPI — MIT
- Uvicorn — BSD-3-Clause
- Pydantic — MIT
- PyYAML — MIT
- httpx — BSD-3-Clause
- aiosqlite — MIT
- Jinja2 — BSD-3-Clause
- psycopg — LGPL-3.0 (library)
- dbt-postgres/dbt-core packages — Apache-2.0
- requests — Apache-2.0
- prometheus-client — Apache-2.0
- pytest/ruff/mypy (dev) — MIT/MIT/MIT

## Notes
- Grafana and Loki are AGPL-3.0 components when distributed/modified as those projects require; this project uses official images as separate runtime services. Review AGPL obligations for your distribution model.
- Pin versions and re-verify licenses for production use.
