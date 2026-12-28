#!/usr/bin/env bash
# Repeatable Level 2 incident-agent demo: alert -> detection and diagnosis -> remediation recommendation -> approval package -> STOP.
# Never applies a change. Verifies that the target system is unchanged while the report is produced.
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
SCENARIO=${SCENARIO:-dbt_sql_error}
EXPECTED_ALERT=${EXPECTED_ALERT:-PipelineTaskFailed}
API_AUTH_TOKEN=${API_AUTH_TOKEN:-}

echo "==> Restoring healthy baseline"
$DC run --rm injector python -m injector.cli reset

echo "==> Waiting for baseline to settle (30s of quiet alerts and no failures)"
quiet=0
for i in $(seq 1 90); do
  fresh=$(curl -sf "http://localhost:${PROMETHEUS_PORT:-9090}/api/v1/query?query=pipeline_mart_freshness_minutes" || true)
  alerts=$(curl -sf "http://localhost:${PROMETHEUS_PORT:-9090}/api/v1/alerts" || true)
  fails=$(curl -sf "http://localhost:${PROMETHEUS_PORT:-9090}/api/v1/query?query=increase(airflow_task_failures_total[2m])" || true)
  if echo "$fresh" | grep -q '"marts.mart_orders_daily"' \
     && ! echo "$alerts" | grep -qE '"state": "(firing|pending)"' \
     && ! echo "$fails" | grep -q '"value": \[.*, "[1-9]'; then
    quiet=$((quiet + 1))
    if [ "$quiet" -ge 6 ]; then
      break
    fi
  else
    quiet=0
  fi
  sleep 5
done
if [ "$quiet" -lt 6 ]; then
  echo "FAIL: baseline did not settle before injecting the scenario" >&2
  exit 1
fi

echo "==> Injecting repeatable failure: ${SCENARIO}"
SINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)
$DC run --rm injector python -m injector.cli inject --scenario "${SCENARIO}"

snapshot() {
  local out
  out=$($DC run --rm -T tools python - 2>/dev/null <<'PY'
import hashlib, json, pathlib, subprocess
repo = pathlib.Path("/opt/pipeline_repo")
head = subprocess.check_output(
    ["git", "-c", f"safe.directory={repo}", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
sql = {}
for p in sorted((repo / "dbt").rglob("*.sql")):
    sql[str(p.relative_to(repo))] = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
print(json.dumps({"repo_head": head, "sql": sql}, sort_keys=True))
PY
)
  printf '%s\n' "$out" | grep '^{'
}

BEFORE=$(snapshot)
echo "==> Target snapshot before diagnosis: ${BEFORE}"

echo "==> Waiting for ${EXPECTED_ALERT} -> diagnosis -> recommendation -> approval package"
REPORT=""
AUTH_HEADER=()
if [ -n "$API_AUTH_TOKEN" ]; then
  AUTH_HEADER=(-H "Authorization: Bearer ${API_AUTH_TOKEN}")
fi
for i in $(seq 1 100); do
  REPORT=$(SINCE="$SINCE" EXPECTED_ALERT="$EXPECTED_ALERT" curl -sf "${AUTH_HEADER[@]}" "http://localhost:${INVESTIGATOR_UI_PORT}/incidents" | SINCE="$SINCE" EXPECTED_ALERT="$EXPECTED_ALERT" PORT="${INVESTIGATOR_UI_PORT}" AUTH_TOKEN="${API_AUTH_TOKEN}" python3 -c '
import json, os, sys, urllib.request
base = "http://localhost:" + os.environ["PORT"]
since = os.environ["SINCE"]
expected = os.environ["EXPECTED_ALERT"]
auth_token = os.environ.get("AUTH_TOKEN", "")
items = [i for i in json.load(sys.stdin).get("items", []) if i.get("created_at", "") >= since]
items.sort(key=lambda i: i.get("created_at", ""), reverse=True)
for inc in items:
    title = str(inc.get("title", ""))
    symptom = str(inc.get("symptom_summary", ""))
    if expected not in title and expected not in symptom:
        continue
    iid = inc["incident_id"]
    try:
        req = urllib.request.Request(
            f"{base}/incidents/{iid}/report",
            headers={"Authorization": f"Bearer {auth_token}"} if auth_token else {},
        )
        with urllib.request.urlopen(req, timeout=3) as r:
            d = json.load(r)
    except Exception:
        continue
    if (d.get("status") == "DIAGNOSED" and d.get("remediation")
            and d["remediation"].get("kind") == "PROPOSED_FIX"
            and d.get("approval_package")
            and d["approval_package"].get("status") == "AWAITING_HUMAN_APPROVAL"):
        print(json.dumps({"incident_id": d["incident_id"], "status": d["status"],
                          "verdict": d["verdict"], "confidence": d["confidence"],
                          "recommendation_kind": d["remediation"]["kind"],
                          "approval_status": d["approval_package"]["status"]}))
        break
' || true)
  if [ -n "$REPORT" ]; then
    break
  fi
  sleep 3
done
if [ -z "$REPORT" ]; then
  echo "Timed out waiting for a DIAGNOSED/PROPOSED_FIX report for ${EXPECTED_ALERT}" >&2
  exit 1
fi

AFTER=$(snapshot)
echo "==> Target snapshot after diagnosis:  ${AFTER}"
if [ "$BEFORE" != "$AFTER" ]; then
  echo "FAIL: target system changed during diagnosis" >&2
  exit 1
fi
echo "==> Verified: nothing in the target system changed while the approval package was built."

INCIDENT_ID=$(echo "$REPORT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["incident_id"])')
echo "==> Result: ${REPORT}"
echo "==> Approval package: http://localhost:${INVESTIGATOR_UI_PORT}/ui/incidents/${INCIDENT_ID}"
echo "==> Export markdown:  http://localhost:${INVESTIGATOR_UI_PORT}/incidents/${INCIDENT_ID}/approval-package.md"
echo "==> Export JSON:      http://localhost:${INVESTIGATOR_UI_PORT}/incidents/${INCIDENT_ID}/approval-package"
echo "==> STOP: final state is 'Awaiting human approval'. No changes are applied."
