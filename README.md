# JARVIS 2030

A hybrid, local-first, cloud-assisted and distributed personal AI platform. JARVIS owns orchestration, identity, permissions, approvals, memory lifecycle, tool registry, audit and verification. External projects are isolated capability providers—not independent supervisors.

> **Status:** Audited control-plane foundation with mandatory authenticated API access, authenticated one-time approvals, registry-enforced approval consumption for sensitive capability tiers, and a persisted local emergency stop. Only read-only capabilities are registered in production today; sensitive execution is covered by registry tests, not enabled tools. Worker dispatch, desktop control, distributed execution and production hardening remain incomplete. This is not a finished autonomous agent or AGI system.

## Quick start (Gemini or local Ollama)

```bash
scripts/setup.sh      # venv, deps, .env with fresh tokens; asks for your Gemini API key (hidden)
scripts/start.sh      # http://127.0.0.1:8000, sign in with JARVIS_ADMIN_TOKEN from .env
```

With `JARVIS_MODEL_PROVIDER=gemini` chat prompts and context are sent to Google; leave it on
`ollama` to stay fully local. Never commit `.env`.

## Locked product architecture

Complete eight-phase scope; hybrid local + cloud + remote-worker infrastructure; desktop and web interfaces; safe allowlisted actions may run automatically while sensitive actions require scoped human approval. See [Final Architecture](docs/FINAL_ARCHITECTURE.md).

## Clone and install

```bash
git clone https://github.com/TheAakashSingh/jarvis-2030.git
cd jarvis-2030
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev,orchestration,mcp,storage]"
scripts/verify.sh   # ruff, mypy, tests with coverage floor, pip-audit

# Authentication is mandatory; the API will not start without these.
export JARVIS_API_TOKEN="$(openssl rand -hex 32)"
export JARVIS_ADMIN_TOKEN="$(openssl rand -hex 32)"
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

Python 3.12 is recommended; CI covers 3.11 and 3.12, a live PostgreSQL migration/persistence integration job, and a Docker image build.

## Authentication and local dashboard

- Authentication is **mandatory** ([ADR 0002](docs/adr/0002-mandatory-authentication-and-principals.md)): the API refuses to start without `JARVIS_API_TOKEN` (>= 32 characters). There is no open loopback mode.
- Every `/v1/*` route requires `Authorization: Bearer <JARVIS_API_TOKEN>`. Only `/health` is public.
- Approvals, emergency stop and worker routes additionally require the separate `JARVIS_ADMIN_TOKEN` (also >= 32 characters and different from the API token).
- Audit events record the configured `JARVIS_API_PRINCIPAL` / `JARVIS_ADMIN_PRINCIPAL`.
- Failed logins, request rates and body sizes are limited (see `.env.example`).
- The web dashboard prompts for the API token after a 401 and keeps it in tab-scoped `sessionStorage`; closing the tab clears it.
- Generate tokens locally with `openssl rand -hex 32`. Never commit them or put them in frontend source.
- Do not expose the service publicly until TLS, secret management, a deployment proxy policy and a full security review are complete.

## Architecture

- **JARVIS Core API:** control plane, policy evaluator, capability registry, durable task lifecycle, memory and audit.
- **Web interface:** local dashboard for task intake, status, registered tools and memory search/creation.
- **LangGraph:** stateful workflow engine; every tool call returns through JARVIS policy.
- **MCP:** standard protocol adapter exposing only JARVIS-registered capabilities.
- **Approval store:** token-authenticated issuance and consumption (`JARVIS_ADMIN_TOKEN`), one-time expiry-bound records tied to the exact action proposal, including canonical invocation arguments.
- **Emergency stop:** authenticated `GET/POST/DELETE /v1/emergency-stop` controls a persisted local stop marker; it blocks non-observe capability execution.
- **Audit log:** local append-only, hash-chained task and tool events; integrity can be checked with `GET /v1/audit/verify`.
- **Memory:** SQLite local mode by default; optional SQLAlchemy PostgreSQL backend selected with `JARVIS_DATABASE_URL`.
- **Workers:** with `JARVIS_SANDBOX_ENABLED=true` and the images from `scripts/build-workers.sh`, JARVIS can run tests in a disposable no-network container (`code.run`), apply the reviewed diff (`code.apply_diff`), commit and push `jarvis/*` branches, and read or submit allowlisted web pages through an isolated browser behind an allowlisting proxy. Every step needs an exact approval and leaves sealed evidence ([ADR 0009](docs/adr/0009-sandboxed-workers.md)). Path-confined `filesystem.list/read` are always available. OpenHands and Browser Use agent loops are not wired.
- **Voice:** push-to-talk and optional wake-word capture from the dashboard, energy VAD endpointing, streaming faster-whisper transcription with partials, Piper spoken replies with barge-in, and a visible mic indicator. Audio stays in memory only and is discarded when the utterance ends ([ADR 0008](docs/adr/0008-voice-pipeline-and-privacy.md)).
- **Ollama:** optional local model runtime; runtime availability must be checked on the host.

## API

- `GET /health` — liveness.
- `GET /v1/system` — runtime stage.
- `GET /v1/audit/verify` — verify local audit-chain integrity.
- `GET /v1/agents` — adapter readiness.
- `GET /v1/tools` — registered tool schemas.
- `POST /v1/tools/{tool_name}/invoke` — policy-gated capability invocation.
- `POST /v1/supervisor/execute` — one explicit tool through LangGraph and JARVIS policy.
- `POST /v1/tasks` — durable task intake into a SQLite-backed single-node queue.
- `GET /v1/tasks` and `GET /v1/tasks/{id}` — list and retrieve persisted tasks.
- `POST /v1/tasks/{id}/cancel` — revoke queued or running task leases.
- `POST /v1/worker/claim` — admin-authenticated worker claims one queued task.
- `POST /v1/worker/{id}/heartbeat` — renew a lease and record one bounded progress step.
- `POST /v1/worker/{id}/complete` and `/fail` — finish a task while holding its valid lease.
- `POST /v1/session/login`, `GET /v1/session`, `POST /v1/session/logout` — browser session (HttpOnly cookie + CSRF token). The dashboard at `/` has screens for chat, tasks, approvals, tools, memory, workers, audit, settings and emergency stop.
- `GET /v1/audit/events`, `GET /v1/workers`, `GET /v1/settings` — read-only data for those screens.
- `POST /v1/plans/preview` — typed plan with tiers and approval needs; creates nothing.
- `GET /v1/tasks/{id}/plan`, `/events`, `/stream` (SSE), `/pending-approval` — plan, history, live progress.
- `POST /v1/tasks/{id}/steps/{step}/approve|reject` and `POST /v1/tasks/{id}/requeue` — admin only.
- `POST /v1/conversations`, `GET /v1/conversations/{id}`, `POST .../messages` (labelled context), `GET .../context` (inspect), `DELETE .../messages` (clear), `POST .../chat/stream` (SSE chat).
- `GET /v1/models/health` — local model provider reachability.
- `GET /v1/evidence`, `GET /v1/evidence/{id}` (re-verifies hashes), `GET /v1/evidence/{id}/files/{name}` (served inert), `GET /v1/sandbox/status`.
- `POST /v1/policy/evaluate` — evaluate a permission proposal.
- `POST /v1/models/ollama/generate` — local Ollama generation.
- `POST /v1/voice/transcribe` — bounded 16 kHz mono PCM WAV transcription.
- `GET /v1/voice/status`, `POST /v1/voice/sessions` (`push_to_talk` or `wake_word`), `POST .../{id}/audio` (raw PCM16 chunks, returns VAD events and partial text), `POST .../{id}/finish`, `DELETE .../{id}` — streaming speech input.
- `POST /v1/voice/speak` (SSE, one PCM chunk per sentence) and `POST /v1/voice/speak/cancel` — spoken replies.
- `POST /v1/memory`, `GET /v1/memory`, `DELETE /v1/memory/{id}`, `GET /v1/memory/{id}/verify-deleted`, `GET /v1/memory/semantic` (gated) — memory with provenance, retention and verified deletion; `GET /v1/memory/{id}/reveal` and `POST /v1/memory/purge` are admin only; `jarvis-memory` CLI handles backup/restore.

Task intake supports idempotency keys. Tasks follow a validated state machine with durable event history. The runtime (`JARVIS_LOCAL_WORKER_ENABLED=true` for the embedded worker, or `jarvis-worker`) plans with a rule-based or validated Ollama planner, enforces deadline/runtime/step budgets, stops at approval gates for exact actions, retries read-only steps with backoff, recovers after restarts, and only marks a task succeeded after its acceptance checks pass. The queue is SQLite-backed and single-node; per-worker credentials, mTLS, a PostgreSQL queue and sandboxed browser/coding workers remain future work. See [ADR 0005](docs/adr/0005-task-runtime-and-conversation-boundaries.md) and [Traceability](docs/TRACEABILITY.md) for what is and is not done.

See [Integration Status](docs/INTEGRATION_STATUS.md), [Security](docs/SECURITY.md), [Threat Model](docs/THREAT_MODEL.md), [Upstream Adoption Plan](docs/UPSTREAM_ADOPTION_PLAN.md) and [Roadmap](docs/ROADMAP.md).
