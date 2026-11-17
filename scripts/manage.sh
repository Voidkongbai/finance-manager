#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT"
export PYTHONPATH="$PROJECT_ROOT/backend/src"
if [[ "${1:-}" == "demo" ]]; then
  shift
  exec "$PROJECT_ROOT/.venv/bin/python" -m finance_manager.demo "$@"
fi
exec "$PROJECT_ROOT/.venv/bin/python" -m finance_manager.admin "$@"
