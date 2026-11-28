#!/usr/bin/env bash
# Single quality gate used locally and by CI.
#
#   scripts/verify.sh                  lint, types, tests + coverage floor, dependency audit
#   VERIFY_SKIP_AUDIT=1 scripts/verify.sh   skip pip-audit (offline machines)
#   VERIFY_DOCKER=1 scripts/verify.sh       also build the container image
#
# All state is redirected to a throwaway directory so the working tree stays clean.
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
SCRATCH="$(mktemp -d)"
trap 'rm -rf "$SCRATCH"' EXIT

export PYTHONDONTWRITEBYTECODE=1
export JARVIS_MEMORY_DB_PATH="$SCRATCH/jarvis.db"
export JARVIS_TASK_DB_PATH="$SCRATCH/tasks.db"
export JARVIS_APPROVAL_DB_PATH="$SCRATCH/approvals.db"
export JARVIS_AUDIT_DB_PATH="$SCRATCH/audit.db"
export JARVIS_CONVERSATION_DB_PATH="$SCRATCH/conversations.db"
export JARVIS_EMERGENCY_STOP_PATH="$SCRATCH/EMERGENCY_STOP"
export COVERAGE_FILE="$SCRATCH/.coverage"

step() { printf '\n==> %s\n' "$1"; }

step "ruff"
"$PYTHON" -m ruff check --no-cache .

step "mypy"
"$PYTHON" -m mypy --cache-dir="$SCRATCH/mypy"

step "pytest with coverage floor (see [tool.coverage.report] fail_under)"
"$PYTHON" -m pytest -p no:cacheprovider --cov --cov-report=term-missing:skip-covered

if [[ "${VERIFY_SKIP_AUDIT:-0}" != "1" ]]; then
  step "pip-audit (installed dependencies)"
  "$PYTHON" -m pip_audit --progress-spinner off --skip-editable
else
  step "pip-audit skipped (VERIFY_SKIP_AUDIT=1)"
fi

if [[ "${VERIFY_DOCKER:-0}" == "1" ]]; then
  step "docker build"
  docker build --pull -t jarvis-2030:verify .
fi

printf '\nAll checks passed.\n'
