#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
git submodule sync --recursive
git submodule update --init --recursive
printf '\nPinned upstream repositories:\n'
git submodule status
