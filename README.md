# JARVIS 2030

A hybrid, local-first, cloud-assisted and distributed personal AI platform. JARVIS owns orchestration, identity, permissions, approvals, memory lifecycle, tool registry, audit and verification. External projects are isolated capability providers—not independent supervisors.

> **Status:** Audited control-plane foundation with authenticated one-time approvals, registry-enforced approval consumption for sensitive capability tiers, and a persisted local emergency stop. Only read-only capabilities are registered in production today; sensitive execution is covered by registry tests, not enabled tools. General API routes remain unauthenticated and loopback-only. Worker dispatch, desktop control, distributed execution and production hardening remain incomplete. This is not a finished autonomous agent or AGI system.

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
ruff check .
pytest
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

Python 3.12 is recommended; CI covers 3.11 and 3.12, a live PostgreSQL migration/persistence integration job, and a Docker image build.

## Architecture

- **JARVIS Core API:** control plane, policy evaluator, capability registry, durable task lifecycle, memory and audit.
- **Web interface:** local dashboard for task intake, status, registered tools and memory search/creation. It is served by the API when `apps/web` is present.
- **LangGraph:** stateful workflow engine; every tool call returns through JARVIS policy.
- **MCP:** standard protocol adapter exposing only JARVIS-registered capabilities.
- **Approval store:** token-authenticated issuance and consumption (`JARVIS_ADMIN_TOKEN`), one-time expiry-bound records tied to the exact action proposal, including canonical invocation arguments, and registry-side atomic consumption. The admin token is a single trusted principal, not a multi-user identity system.
- **Emergency stop:** authenticated `GET/POST/DELETE /v1/emergency-stop` controls a persisted local stop marker; it blocks non-observe capability execution.
- **Audit log:** local append-only, hash-chained task and tool events; integrity can be checked with `GET /v1/audit/verify`.
- **Memory:** SQLite local mode by default; optional SQLAlchemy PostgreSQL backend selected with `JARVIS_DATABASE_URL`. Apply schema changes using `alembic upgrade head`.
- **OpenHands:** vendored coding-worker source; isolated Agent Server adapter is not enabled.
- **Browser Use:** vendored browser-worker source; dedicated profile and domain/approval policy are not enabled.
- **Voice:** bounded WAV transcription adapter uses optional faster-whisper on CPU; microphone capture, wake-word runtime and TTS are not enabled.
- **Ollama:** optional local model runtime; runtime availability must be checked on the host.

## API

- `GET /health` — liveness.
- `GET /v1/system` — runtime stage.
- `GET /v1/audit/verify` — verify local audit-chain integrity.
- `GET /v1/agents` — truthful adapter readiness.
- `GET /v1/tools` — registered tool schemas.
- `POST /v1/tools/{tool_name}/invoke` — policy-gated capability invocation.
- `POST /v1/supervisor/execute` — one explicit tool through LangGraph and JARVIS policy.
- `POST /v1/tasks` — durable planning intake; does not dispatch workers.
- `GET /v1/tasks` and `GET /v1/tasks/{id}` — list and retrieve persisted tasks.
- `POST /v1/tasks/{id}/cancel` — cancel an undispatched task.
- `POST /v1/policy/evaluate` — evaluate a permission proposal.
- `POST /v1/models/ollama/generate` — local Ollama generation.
- `POST /v1/voice/transcribe` — bounded 16 kHz mono PCM WAV transcription; install `.[voice]` to enable faster-whisper.
- `POST /v1/memory` and `GET /v1/memory` — local memory.

Open `http://127.0.0.1:8000/` for the local web dashboard after starting the API.

Run the MCP stdio adapter separately with `jarvis-mcp`. Optional local model: `ollama serve`, then `ollama pull qwen2.5:3b`.

## Safety and deployment

Only `system.health` and bounded `memory.search` are registered initially. The registry rejects observe-tier tools that are not explicitly allowlisted or are not marked read-only. Approval digests include the requested arguments so a changed payload cannot reuse an approval. There is no arbitrary shell, filesystem write, browser action, coding execution or deployment capability. The API binds to localhost by default. Do not expose it publicly without authentication, authorization, TLS, rate limiting, secret management and audit hardening.

Task intake supports idempotency keys and stores deadlines and runtime/step budget metadata, but those budgets are not enforced until worker execution is enabled. SQLite task, approval and audit persistence are local single-node foundations, not a distributed queue or production identity system. Approval issuance and emergency-stop controls require `JARVIS_ADMIN_TOKEN`; set it only in the local environment or a secret manager. General task, memory, model and tool API routes are still unauthenticated, so keep the API bound to loopback. The emergency-stop marker is local to one host. No sensitive production tool is registered yet, and task runtime/step budgets remain metadata until worker execution is implemented.

See [Integration Status](docs/INTEGRATION_STATUS.md), [Security](docs/SECURITY.md), [Threat Model](docs/THREAT_MODEL.md), [Upstream Adoption Plan](docs/UPSTREAM_ADOPTION_PLAN.md) and [Roadmap](docs/ROADMAP.md).
