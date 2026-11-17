#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT"
python3.13 -m venv .venv
# 网络环境仅用于当前命令，不修改系统或全局配置。
env https_proxy=http://127.0.0.1:7897 http_proxy=http://127.0.0.1:7897 'no_proxy=localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local' .venv/bin/python -m pip install -r backend/requirements-test.lock
env https_proxy=http://127.0.0.1:7897 http_proxy=http://127.0.0.1:7897 'no_proxy=localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local' npm --prefix frontend ci --no-audit --no-fund
npm --prefix frontend run build
env https_proxy=http://127.0.0.1:7897 http_proxy=http://127.0.0.1:7897 'no_proxy=localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local' .venv/bin/python -m pip install --no-deps -e backend
