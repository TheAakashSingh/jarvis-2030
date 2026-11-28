#!/usr/bin/env bash
# Build the sandbox worker images. The browser image bundles Chromium (a few hundred MB).
#   scripts/build-workers.sh            build both
#   scripts/build-workers.sh browser    build one
set -euo pipefail
cd "$(dirname "$0")/.."
which="${1:-all}"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

if [[ "$which" == "all" || "$which" == "browser" ]]; then
  cp workers/browser/Dockerfile workers/browser/browser_worker.py "$stage/"
  cp services/core-api/src/jarvis_core/egress_proxy.py "$stage/"
  docker build -t "${JARVIS_BROWSER_WORKER_IMAGE:-jarvis-browser-worker:local}" "$stage"
fi
if [[ "$which" == "all" || "$which" == "code" ]]; then
  docker build -t "${JARVIS_CODE_WORKER_IMAGE:-jarvis-code-worker:local}" workers/code
fi
