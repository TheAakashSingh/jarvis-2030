#!/usr/bin/env bash
# Dependency audit, SBOM and container image scan. Needs network for pip-audit and trivy.
#   scripts/supply_chain.sh [OUT_DIR]      env: PYTHON, IMAGES="jarvis-code-worker:local ..."
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"
OUT="${1:-./supply-chain}"
mkdir -p "$OUT"

echo "==> pip-audit"
"$PYTHON" -m pip_audit --progress-spinner off --skip-editable | tee "$OUT/pip-audit.txt"

echo "==> SBOM"
"$PYTHON" scripts/sbom.py "$OUT/sbom.cdx.json"

echo "==> image scan (trivy via Docker; fails on HIGH/CRITICAL with a fix available)"
status=0
for image in ${IMAGES:-jarvis-code-worker:local jarvis-browser-worker:local}; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then echo "skip $image (not built)"; continue; fi
  docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "$HOME/.cache/trivy:/root/.cache" \
    aquasec/trivy:latest image --quiet --ignore-unfixed --severity HIGH,CRITICAL --exit-code 1 \
    "$image" | tee "$OUT/trivy-${image//[:\/]/_}.txt" || status=1
done
exit $status
