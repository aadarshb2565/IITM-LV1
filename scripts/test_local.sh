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
  # Try binary wheels first; if unavailable, fall back to pure-python pydantic v1.
  if ! PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1 python -m pip install --only-binary=:all: \
      "pydantic==2.10.6" "PyYAML==6.0.2" "httpx==0.27.2" "fastapi==0.115.6" "pytest==8.3.4" "pytest-asyncio==0.24.0" >/tmp/opencode/pip-test-install.log 2>&1; then
    python -m pip install "pydantic==1.10.22" "PyYAML==6.0.2" "httpx==0.27.2" "fastapi==0.115.6" "pytest==8.3.4" "pytest-asyncio==0.24.0" >/tmp/opencode/pip-test-install.log 2>&1
  fi
else
  source "$VENV/bin/activate"
fi

export PYTHONPATH="$ROOT/services/investigator:$ROOT/services/gateway:$ROOT/services/warehouse_reader:$ROOT/services/change_log:$ROOT/demo/services/injector"
cd "$ROOT"
python -m pytest -q tests/unit tests/safety "$@"
