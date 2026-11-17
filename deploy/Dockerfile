# 仅未来部署使用；本次开发不执行Docker。
FROM node:22-slim AS ui
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_MODE=production DATABASE_PATH=/app/data/finance.sqlite3
WORKDIR /app
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock \
    && groupadd --gid 10001 finance \
    && useradd --uid 10001 --gid 10001 --no-create-home finance \
    && mkdir /app/data /app/backups && chown -R finance:finance /app
COPY --chown=finance:finance backend/src/finance_manager ./finance_manager
COPY --from=ui --chown=finance:finance /build/backend/src/finance_manager/static ./finance_manager/static
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
 CMD python -c "import os,urllib.request,urllib.parse; h=urllib.parse.urlsplit(os.environ['APP_ORIGIN']).netloc; urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/health',headers={'Host':h}),timeout=3).read()"
CMD ["uvicorn","finance_manager.api:app","--host","0.0.0.0","--port","8000","--workers","1","--no-access-log","--no-proxy-headers"]
