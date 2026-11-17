FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    APP_MODE=production DATABASE_PATH=/app/data/finance.sqlite3
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock \
    && groupadd --gid 10001 finance \
    && useradd --uid 10001 --gid 10001 --no-create-home finance \
    && mkdir /app/data /app/backups \
    && chown -R finance:finance /app
COPY --chown=finance:finance finance_manager ./finance_manager
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3).read()"
CMD ["uvicorn", "finance_manager.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
