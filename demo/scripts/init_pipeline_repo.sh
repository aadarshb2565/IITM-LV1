#!/usr/bin/env bash
# Seed a small realistic pipeline Git repository with historical commits.
# Designed to run inside the `tools` container (git available; no host git required).
set -euo pipefail

ROOT=${ROOT:-/workspace}
REPO=${REPO:-${ROOT}/demo/platform/pipeline_repo}

if [ -d "${REPO}/.git" ]; then
  echo "pipeline repo already initialized"
  exit 0
fi

mkdir -p "${REPO}/dags" "${REPO}/dbt/models/staging" "${REPO}/dbt/models/marts" "${REPO}/docs" "${REPO}/config"
cp "${ROOT}/demo/platform/airflow/dags/daily_pipeline.py" "${REPO}/dags/daily_pipeline.py"
cp "${ROOT}/demo/platform/dbt/dbt_project.yml" "${REPO}/dbt/dbt_project.yml"
cp "${ROOT}/demo/platform/dbt/models/staging/"*.sql "${REPO}/dbt/models/staging/"
cp "${ROOT}/demo/platform/dbt/models/marts/"*.sql "${REPO}/dbt/models/marts/"

cd "${REPO}"
git config --global --add safe.directory "${REPO}"
git init -q
git config user.name "data-platform-bot"
git config user.email "platform-bot@example.invalid"

commit_at() {
  local date="$1" msg="$2"
  GIT_AUTHOR_DATE="${date}" GIT_COMMITTER_DATE="${date}" git add -A
  GIT_AUTHOR_DATE="${date}" GIT_COMMITTER_DATE="${date}" git commit -q -m "${msg}"
}

cat > docs/README.md <<'EOF'
# Data pipeline repository

Orchestration DAGs and transformation models for the demo data platform.
EOF
commit_at "2026-11-01T09:00:00+00:00" "Initial pipeline skeleton"

cat > config/quality.yml <<'EOF'
checks:
  freshness_max_minutes: 60
  null_rate_max: 0.05
EOF
commit_at "2026-11-10T11:20:00+00:00" "Add pipeline freshness and quality thresholds"

cat >> docs/README.md <<'EOF'

## Ownership
- Ingestion: source API -> object landing -> raw tables
- Transformations: dbt staging and marts
EOF
commit_at "2026-11-21T14:05:00+00:00" "Document pipeline ownership"

# Baseline healthy marker commit (recent enough to be visible in code-diff checks during demos)
cat >> docs/README.md <<'EOF'

## Release notes
- Baseline: stable staging order projection (`order_id..updated_at`).
EOF
commit_at "2026-12-23T16:40:00+00:00" "Baseline staging projection verified"

# Demo injector (non-root) needs to write a realistic commit during fault injection.
chmod -R a+rwX "${REPO}"

echo "pipeline repo initialized with $(git rev-list --count HEAD) commits"
