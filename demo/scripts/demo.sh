#!/usr/bin/env bash
set -euo pipefail

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

DC=${DC:-"docker compose --env-file .env -f docker-compose.yml -f demo/docker-compose.yml"}
AIRFLOW_PORT=${AIRFLOW_PORT:-8080}
INVESTIGATOR_UI_PORT=${INVESTIGATOR_UI_PORT:-8088}
PROMETHEUS_PORT=${PROMETHEUS_PORT:-9090}
ALERTMANAGER_PORT=${ALERTMANAGER_PORT:-9093}
GRAFANA_PORT=${GRAFANA_PORT:-3000}
CHANGE_LOG_PORT=${CHANGE_LOG_PORT:-8103}
DEMO_INJECT=${DEMO_INJECT:-dbt_sql_error}

echo "==> Seeding pipeline Git repository (realistic history for code-diff checks)"
$DC --profile tools run --rm tools bash /workspace/demo/scripts/init_pipeline_repo.sh

echo "==> Starting demo platform (this can take a few minutes on first run)"
$DC up -d --build

echo "==> Waiting for core services..."
for url in \
  "http://localhost:${PROMETHEUS_PORT}/-/healthy" \
  "http://localhost:${ALERTMANAGER_PORT}/-/healthy" \
  "http://localhost:${LOKI_PORT:-3100}/ready" \
  "http://localhost:${CHANGE_LOG_PORT}/health" \
  "http://localhost:${INVESTIGATOR_UI_PORT}/health" \
  "http://localhost:${AIRFLOW_PORT}/health"; do
  echo "waiting for $url"
  for i in $(seq 1 60); do
    if curl -sf "$url" >/dev/null 2>&1; then echo "ok: $url"; break; fi
    sleep 3
    if [ "$i" -eq 60 ]; then echo "timeout waiting for $url"; exit 1; fi
  done
done

echo "==> Waiting for healthy pipeline baseline..."
$DC exec -T injector python -m injector.cli reset
for i in $(seq 1 90); do
  latest=$(curl -sf -u admin:admin "http://localhost:${AIRFLOW_PORT}/api/v1/dags/daily_pipeline/dagRuns?limit=1&order_by=-start_date" || true)
  fresh=$(curl -sf "http://localhost:${PROMETHEUS_PORT}/api/v1/query?query=pipeline_mart_freshness_minutes" || true)
  alerts=$(curl -sf "http://localhost:${PROMETHEUS_PORT}/api/v1/alerts" || true)
  if echo "$latest" | grep -q '"state": "success"' \
     && echo "$fresh" | grep -q '"marts.mart_orders_daily"' \
     && ! echo "$fresh" | grep -q '"9999"' \
     && ! echo "$alerts" | grep -q '"state": "firing"'; then
    echo "healthy baseline confirmed"
    break
  fi
  sleep 3
  if [ "$i" -eq 90 ]; then echo "warning: baseline did not fully settle; continuing"; fi
done

if [ -n "${DEMO_INJECT}" ]; then
  echo "==> Injecting demo fault: ${DEMO_INJECT}"
  $DC run --rm injector python -m injector.cli inject --scenario "${DEMO_INJECT}"
  before=$(find reports/out -name report.json 2>/dev/null | wc -l)
  echo "==> Waiting for alert -> investigation report..."
  for i in $(seq 1 100); do
    after=$(find reports/out -name report.json 2>/dev/null | wc -l)
    if [ "$after" -gt "$before" ]; then
      echo "new diagnosis report generated ($after total)"
      break
    fi
    sleep 3
    if [ "$i" -eq 100 ]; then echo "warning: no new report within 300s"; fi
  done
fi

echo "==> Platform is up."
echo "UI:            http://localhost:${INVESTIGATOR_UI_PORT}/"
echo "Prometheus:    http://localhost:${PROMETHEUS_PORT}/"
echo "Alertmanager:  http://localhost:${ALERTMANAGER_PORT}/"
echo "Grafana:       http://localhost:${GRAFANA_PORT}/ (admin/admin)"
echo "Airflow:       http://localhost:${AIRFLOW_PORT}/ (admin/admin)"
echo
cat <<EOF
Next steps:
  - Open the diagnosis → recommendation → approval package UI: http://localhost:${INVESTIGATOR_UI_PORT}/
  - Run the repeatable alert-to-approval-gate demo: make demo-level2
  - Inject another fault: make inject SCENARIO=<name>
  - Restore baseline:     make reset

For a no-LLM demo, keep LLM_PROVIDER=mock (the default); the investigator uses a deterministic
config-driven fallback and still produces evidence-based reports (labelled in the trace).
EOF
