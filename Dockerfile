FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY services/core-api/src ./services/core-api/src
RUN pip install --no-cache-dir .
RUN useradd --create-home --uid 10001 jarvis
USER jarvis

EXPOSE 8000
CMD ["uvicorn", "jarvis_core.main:app", "--host", "0.0.0.0", "--port", "8000"]
