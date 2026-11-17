#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT"
mkdir -p artifacts/reports/auth
npm --prefix frontend run typecheck
npm --prefix frontend test -- --reporter=json --outputFile=../artifacts/reports/auth/frontend-tests.json
npm --prefix frontend run build
cd backend
env PYTHONPATH="$PROJECT_ROOT/backend/src" "$PROJECT_ROOT/.venv/bin/python" -m pytest --junitxml="$PROJECT_ROOT/artifacts/reports/auth/backend-tests.xml"
