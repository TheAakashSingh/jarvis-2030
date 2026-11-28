FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    JARVIS_MEMORY_DB_PATH=/data/jarvis.db \
    JARVIS_TASK_DB_PATH=/data/tasks.db \
    JARVIS_APPROVAL_DB_PATH=/data/approvals.db \
    JARVIS_AUDIT_DB_PATH=/data/audit.db \
    JARVIS_EMERGENCY_STOP_PATH=/data/EMERGENCY_STOP

WORKDIR /app
COPY pyproject.toml README.md alembic.ini ./
COPY migrations ./migrations
COPY apps/web ./apps/web
COPY services/core-api/src ./services/core-api/src
RUN pip install --no-cache-dir ".[storage]" \
    && useradd --create-home --uid 10001 jarvis \
    && mkdir -p /data \
    && chown -R jarvis:jarvis /data
USER jarvis

EXPOSE 8000
CMD ["sh", "-c", "if [ -n \"$JARVIS_DATABASE_URL\" ]; then alembic upgrade head; fi; exec uvicorn jarvis_core.main:app --host 0.0.0.0 --port 8000"]
