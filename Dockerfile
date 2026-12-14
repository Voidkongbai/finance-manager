# syntax=docker/dockerfile:1

FROM --platform=$BUILDPLATFORM node:22-slim AS ui
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    APP_MODE=development \
    APP_ORIGIN=http://127.0.0.1:8000 \
    DATABASE_PATH=/app/data/finance.sqlite3 \
    AGENT_KEY_PATH=/app/runtime/.agent_master.key \
    TZ=Asia/Shanghai

WORKDIR /app
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock \
    && printf '#!/bin/sh\nexec python -m finance_manager.admin "$@"\n' > /usr/local/bin/finance-admin \
    && chmod 0755 /usr/local/bin/finance-admin \
    && groupadd --gid 10001 finance \
    && useradd --uid 10001 --gid 10001 --no-create-home finance \
    && mkdir -p /app/data /app/backups /app/runtime \
    && chown -R finance:finance /app

COPY --chown=finance:finance backend/src/finance_manager ./finance_manager
COPY --from=ui --chown=finance:finance /build/backend/src/finance_manager/static ./finance_manager/static

USER 10001:10001
EXPOSE 8000
VOLUME ["/app/data", "/app/backups", "/app/runtime"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os,urllib.request; from finance_manager.security import Config; m=os.environ.get('APP_MODE','development'); o=os.environ.get('APP_ORIGIN','http://127.0.0.1:8000' if m=='development' else ''); c=Config.make(m,o); urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/health',headers={'Host':c.authority}),timeout=3).read()"

CMD ["uvicorn", "finance_manager.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers"]
