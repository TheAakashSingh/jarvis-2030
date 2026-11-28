# Disposable browser worker. Runs as an unprivileged user with a read-only root filesystem and no
# direct network: all traffic goes through the egress proxy sidecar (see docs/adr/0009).
FROM python:3.12-slim
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir playwright==1.65.2
# The Playwright driver (node) needs libatomic before it can install the browser.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
 && playwright install --with-deps chromium \
 && chmod -R a+rX /ms-playwright \
 && rm -rf /var/lib/apt/lists/*
COPY browser_worker.py egress_proxy.py /opt/jarvis/
WORKDIR /tmp
ENTRYPOINT ["python", "/opt/jarvis/browser_worker.py"]
