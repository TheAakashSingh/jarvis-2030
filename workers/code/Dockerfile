# Disposable code-task worker: tests and linters run against a throwaway copy of the workspace.
# Bake project dependencies into a derived image; the container has no network at run time.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
RUN pip install --no-cache-dir pytest==9.0.3 ruff
WORKDIR /work
