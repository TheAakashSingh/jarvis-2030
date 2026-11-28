#!/usr/bin/env bash
# One-time setup: virtualenv, dependencies and a private .env with fresh tokens.
#   scripts/setup.sh                 prompts for an optional Gemini API key (input hidden)
#   GEMINI_API_KEY=... scripts/setup.sh   non-interactive
set -euo pipefail
cd "$(dirname "$0")/.."

[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install -q -e ".[dev]"

if [[ -e .env ]]; then
  echo ".env already exists; leaving it untouched (delete it to regenerate)."
else
  key="${GEMINI_API_KEY:-}"
  if [[ -z "$key" && -t 0 ]]; then
    read -r -s -p "Gemini API key (Enter to use local Ollama instead): " key; echo
  fi
  token() { .venv/bin/python -c 'import secrets;print(secrets.token_urlsafe(32))'; }
  umask 077
  {
    echo "JARVIS_API_TOKEN=$(token)"
    echo "JARVIS_ADMIN_TOKEN=$(token)"
    echo "JARVIS_LOCAL_WORKER_ENABLED=true"
    echo "JARVIS_MEMORY_ENCRYPTION_KEY=$(.venv/bin/python -c 'from jarvis_core.memory import MemoryCipher as M;print(M.generate_key())')"
    if [[ -n "$key" ]]; then
      echo "JARVIS_MODEL_PROVIDER=gemini"
      echo "JARVIS_GEMINI_API_KEY=$key"
      echo "JARVIS_GEMINI_MODEL=${GEMINI_MODEL:-gemini-2.5-flash}"
    fi
  } > .env
  echo "Wrote .env (mode 600). It holds your tokens; it is git-ignored."
fi
echo "Next: scripts/start.sh  then open http://127.0.0.1:8000 and sign in with a token from .env"
