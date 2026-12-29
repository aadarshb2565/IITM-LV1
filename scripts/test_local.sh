#!/usr/bin/env bash
set -euo pipefail

# Local fallback test runner (no Docker build needed). Useful when Python 3.14 wheels
# make pydantic-core source builds slow/unavailable in minimal environments.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${VENV:-/tmp/opencode/venv-tests}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON_BIN" -m venv "$VENV"
  source "$VENV/bin/activate"
  python -m pip install --upgrade pip >/dev/null
  # Try binary wheels first; if unavailable, fall back to building from source.
  if ! python -m pip install --only-binary=:all: \
      "pydantic>=2.8.0,<3.0.0" "PyYAML>=6.0.2,<7.0.0" "httpx>=0.27.0,<1.0.0" \
      "fastapi>=0.115.0,<1.0.0" "pytest>=8.3.4" "pytest-asyncio==0.24.0" \
      "aiosqlite>=0.20.0,<1.0.0" "psycopg[binary]>=3.2.1,<4.0.0" \
      "jsonschema>=4.20.0,<5.0.0" "python-dateutil>=2.9.0,<3.0.0" \
      "jinja2>=3.1.4,<4.0.0" "requests>=2.31.0,<3.0.0" >/tmp/opencode/pip-test-install.log 2>&1; then
    python -m pip install \
      "pydantic>=2.8.0,<3.0.0" "PyYAML>=6.0.2,<7.0.0" "httpx>=0.27.0,<1.0.0" \
      "fastapi>=0.115.0,<1.0.0" "pytest>=8.3.4" "pytest-asyncio==0.24.0" \
      "aiosqlite>=0.20.0,<1.0.0" "psycopg[binary]>=3.2.1,<4.0.0" \
      "jsonschema>=4.20.0,<5.0.0" "python-dateutil>=2.9.0,<3.0.0" \
      "jinja2>=3.1.4,<4.0.0" "requests>=2.31.0,<3.0.0" >/tmp/opencode/pip-test-install.log 2>&1
  fi
else
  source "$VENV/bin/activate"
fi

export PYTHONPATH="$ROOT/services/investigator:$ROOT/services/gateway:$ROOT/services/warehouse_reader:$ROOT/services/change_log:$ROOT/demo/services/injector"
export CONFIG_DIR="$ROOT/config"
export PROMPTS_DIR="$ROOT/prompts"
export KNOWLEDGE_DIR="$ROOT/knowledge"
export REPORTS_DIR="$ROOT/reports/out"
export TOPOLOGY_PATH="$ROOT/config/topology.yaml"
export ARCHITECTURE_PATH="$ROOT/config/architecture.md"
export INVESTIGATOR_DB="$ROOT/reports/out/incidents.db"
export GATEWAY_TOKEN="test-gateway-token"
export API_AUTH_TOKEN="test-api-auth-token"
export WEBHOOK_TOKEN="test-webhook-token"
cd "$ROOT"
python -m pytest -q tests/unit tests/safety "$@"