# Local Development Runbook

## Prerequisites
- Python 3.11+ (3.12 recommended).
- Optional Docker Engine + Compose plugin.
- Optional Ollama installed on the host with a model pulled (default: `qwen2.5:3b`).

## Run locally
```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

OpenAPI docs: http://127.0.0.1:8000/docs

## Optional local model
```bash
ollama serve
ollama pull qwen2.5:3b
```
Then call `POST /v1/models/ollama/generate` with JSON such as:
```json
{"prompt":"Explain the purpose of JARVIS 2030"}
```

## Optional LangGraph planning adapter
```bash
pip install -e ".[orchestration]"
```
The graph is planning-only. It does not call tools.

## Tests
```bash
pip install -e ".[dev]"
ruff check .
pytest
```

## Data and privacy
SQLite data is stored at `JARVIS_MEMORY_DB_PATH` (default `./data/jarvis.db`). This MVP does not encrypt the database at rest. The API requires bearer authentication (`JARVIS_API_TOKEN`, `JARVIS_ADMIN_TOKEN`). Keep the API bound to loopback and do not store credentials or highly sensitive data. Back up the database before upgrades.

## Voice

```bash
pip install -e '.[voice]'
# Piper voices: https://github.com/rhasspy/piper/blob/master/VOICES.md (download the .onnx and .onnx.json)
export JARVIS_VOICE_TTS_ENGINE=piper JARVIS_VOICE_PIPER_VOICE_PATH=/models/en_US-lessac-low.onnx
export JARVIS_VOICE_WAKE_WORD_ENABLED=true     # optional hands-free mode
```

Open the dashboard on `http://127.0.0.1:8000` (browsers allow the microphone on loopback or HTTPS
only), hold "Hold to talk", and optionally tick "Speak replies". The `faster-whisper` model is
downloaded on first use (`JARVIS_VOICE_MODEL_SIZE`: `tiny.en` for speed, `base`/`small` for accuracy).
`GET /v1/voice/status` reports what is available and why anything is not. Measure your machine with
`PYTHONPATH=services/core-api/src python scripts/voice_bench.py --voice /models/en_US-lessac-low.onnx`.
Real-model tests run with `JARVIS_TEST_PIPER_VOICE=/models/en_US-lessac-low.onnx pytest tests/test_voice_real.py tests/e2e/test_voice_ui.py`
and skip otherwise. Check the real microphone and speakers by hand before relying on voice.

## Sandboxed workers

```bash
scripts/build-workers.sh                       # code (small) and browser (about 2 GB with Chromium)
export JARVIS_SANDBOX_ENABLED=true JARVIS_WORKSPACE=$HOME/projects
export JARVIS_BROWSER_ALLOWED_DOMAINS=docs.python.org,*.example.org   # enables browser.* tools
export JARVIS_GIT_PUSH_REMOTES=origin                                  # enables git.push
```

`GET /v1/sandbox/status` shows Docker and image readiness. Evidence lives in `JARVIS_EVIDENCE_DIR` and is browsable on the dashboard Workers screen. For a hard disk cap put `JARVIS_SANDBOX_DIR` on a quota-limited filesystem. Container tests: `pytest -m docker`. Do not put secrets in task goals or form fields: they appear in plans and approvals.

## Desktop control

```bash
export JARVIS_DESKTOP_ENABLED=true   # needs grim (Wayland) or ImageMagick `import` (X11), and xdotool for input
```

Open the dashboard Emergency screen as admin, grant `screen` and/or `input` for a few minutes with a reason, then approve each `desktop.*` action. Revoke any time; the emergency stop revokes everything. `xdotool` reaches X11/XWayland windows only. Desktop shell: see `apps/desktop/README.md`.

## Remote workers

```bash
python scripts/dev_pki.py ./data/pki worker-eu-1 --region eu   # dev CA, certs, enrollment JSON
# set the printed JARVIS_REMOTE_* variables, restart the core, then POST the JSON to /v1/remote/workers
```

Revoke with `DELETE /v1/remote/workers/{id}` (admin); watch `GET /v1/remote/workers` for `online`/`lost`. Pin tasks with the constraint `region:<name>`. Use your own CA in production.

## Operations

- Metrics: `GET /metrics` (bearer token). Alerts: `ops/alerts.yml`; SLOs: `docs/SLO.md`; per-alert runbooks: `docs/runbooks/`.
- Every response carries `traceparent` and `x-request-id`; log lines can include `%(trace_id)s`.
- Backups: `scripts/backup.py`; DR drill: `scripts/dr_drill.py`. Load: `scripts/load_test.py URL --token ...`.
- Supply chain: `scripts/supply_chain.sh`. Release: `docs/RELEASE_CHECKLIST.md`.

## TLS and network exposure
The API speaks plain HTTP and is meant to bind to loopback. For any remote access, terminate TLS
at a reverse proxy (for example Caddy or nginx) on the same host, keep `JARVIS_HOST` on loopback,
forward only the `/v1` and `/health` paths, and keep the proxy's own access policy in front of the
bearer tokens. The per-client failed-login throttle keys on the TCP peer address, so behind a proxy
it sees the proxy; configure rate limiting at the proxy as well. Do not expose the API publicly
until the security acceptance items in `docs/TRACEABILITY.md` are complete.

## Memory backup, restore and deletion drill

Backups are consistent SQLite copies with a SHA-256 manifest (`<file>.manifest.json`).

```bash
jarvis-memory backup /secure/backups/memory-$(date +%F).bak   # refuses to overwrite
jarvis-memory purge                                           # delete expired records now
jarvis-memory verify-deletion 42                              # exit 1 if any copy remains
# Stop the API first, then:
jarvis-memory restore /secure/backups/memory-2030-01-01.bak
```

`restore` verifies the checksum and integrity, replays deletions made since the backup, and
swaps the file atomically. It does **not** keep the previous database. Treat old backups as
containing deleted data: expire them on the same schedule as the records.

Quarterly drill: back up, delete a record, restore, then confirm `verify-deletion` is clean and
the record is still gone (automated as `test_backup_restore_drill_*`). Losing
`JARVIS_MEMORY_ENCRYPTION_KEY` makes sensitive records unrecoverable; store it in a secret
manager separate from the backups. PostgreSQL deployments use `pg_dump` and are not covered by
`jarvis-memory`.
