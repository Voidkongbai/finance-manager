#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT"
export PYTHONPATH="$PROJECT_ROOT/backend/src"
# 不改现有data路径。仅显式--demo使用独立演示库，其他情况由DATABASE_PATH配置。
if [[ "${1:-}" == "--demo" ]]; then
  export DATABASE_PATH="$PROJECT_ROOT/.demo/demo.sqlite3"
  if [[ ! -f "$DATABASE_PATH" ]]; then echo '演示库不存在，请先执行演示初始化。' >&2; exit 1; fi
fi
export APP_MODE=development
if [[ "${1:-}" == "--hot" ]]; then
  export APP_ORIGIN=http://127.0.0.1:5173
  "$PROJECT_ROOT/.venv/bin/python" -m uvicorn finance_manager.api:app --host 127.0.0.1 --port 8000 --workers 1 --no-proxy-headers --no-access-log &
  API_PID=$!
  trap 'kill "$API_PID" 2>/dev/null || true' EXIT INT TERM
  npm --prefix frontend run dev
else
  export APP_ORIGIN=http://127.0.0.1:8000
  npm --prefix frontend run build
  exec "$PROJECT_ROOT/.venv/bin/python" -m uvicorn finance_manager.api:app --host 127.0.0.1 --port 8000 --workers 1 --no-proxy-headers --no-access-log
fi
