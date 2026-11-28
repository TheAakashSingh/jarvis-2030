#!/usr/bin/env bash
# Start, stop or check the EricTechPro desktop app and the local Gemini relay it uses.
#   scripts/eric.sh start    relay on 127.0.0.1:8099, then the app
#   scripts/eric.sh stop     stop both
#   scripts/eric.sh status   show what is running
set -euo pipefail
cd "$(dirname "$0")/.."

APP="${JARVIS_ERIC_APP:-$HOME/Applications/Jarvis.AppImage}"
PORT="${JARVIS_RELAY_PORT:-8099}"
LOG_DIR="$PWD/data/logs"
mkdir -p "$LOG_DIR"

relay_up() { curl -s -m 2 -o /dev/null "http://127.0.0.1:$PORT/"; [[ $? -eq 0 ]]; }
app_up() { pgrep -x jarvis >/dev/null; }

status() {
  if relay_up; then echo "relay:  running on 127.0.0.1:$PORT"; else echo "relay:  stopped"; fi
  if app_up; then echo "app:    running"; else echo "app:    stopped"; fi
}

start() {
  if [[ ! -f .env ]]; then echo "Run scripts/setup.sh first (no .env found)."; exit 1; fi
  if [[ ! -x "$APP" ]]; then echo "EricTechPro app not found at $APP"; exit 1; fi
  if ! relay_up; then
    setsid nohup .venv/bin/python scripts/gemini_relay.py >"$LOG_DIR/relay.log" 2>&1 </dev/null &
    for _ in $(seq 1 20); do relay_up && break; sleep 1; done
  fi
  if ! app_up; then
    APPIMAGE_EXTRACT_AND_RUN=1 setsid nohup "$APP" >"$LOG_DIR/eric-app.log" 2>&1 </dev/null &
    sleep 5
  fi
  status
}

stop() {
  pkill -x jarvis 2>/dev/null || true
  pkill -f "jarvis-voice" 2>/dev/null || true
  pkill -f "jarvis-node" 2>/dev/null || true
  pkill -f "scripts/gemini_relay.py" 2>/dev/null || true
  sleep 2
  status
}

case "${1:-status}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "usage: scripts/eric.sh [start|stop|status]"; exit 2 ;;
esac
