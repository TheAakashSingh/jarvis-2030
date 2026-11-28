#!/usr/bin/env bash
# Start JARVIS on loopback using the settings in .env.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -f .env ]] || { echo "Run scripts/setup.sh first"; exit 1; }
set -a; . ./.env; set +a
exec .venv/bin/uvicorn jarvis_core.main:app --app-dir services/core-api/src \
  --host "${JARVIS_HOST:-127.0.0.1}" --port "${JARVIS_PORT:-8000}"
