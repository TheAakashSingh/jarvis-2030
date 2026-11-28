# Integration Status

Updated: 2026-11-28

## Integrated and wired

| Component | Status | Evidence |
|---|---|---|
| FastAPI control plane | Implemented | Health, system, agents, tools, policy and memory endpoints |
| General API authentication | Implemented (single shared bearer token) | Optional `JARVIS_API_TOKEN` protects all general `/v1/*` routes; non-loopback binding requires a 32+ character token |
| JARVIS capability registry | Implemented (T0 active; sensitive path tested) | Typed registry; sensitive invocation requires exact one-time approval consumption; no sensitive tools are registered in production yet |
| System health | Integrated | Read-only CPU, memory, disk and platform tool |
| Memory search | Integrated | Bounded SQLite text search registered as a read-only tool |
| LangGraph | Integrated (bounded) | Supervisor graph invokes the JARVIS registry; it cannot bypass policy |
| MCP Python SDK | Integrated (bounded) | Optional stdio server exposes the same two registered read-only tools |
| Ollama / Gemini | Adapters with streaming chat (`providers.py`); select with `JARVIS_MODEL_PROVIDER` | Gemini unit-tested with a mock transport; real Google call needs your key. Ollama needs a pulled model |
| PostgreSQL memory backend | Implemented | Optional SQLAlchemy adapter, psycopg 3 URL handling and Alembic baseline; CI live integration |
| Memory export/delete | Implemented | Paginated export and delete endpoints; metadata-only audit events |
| Local web dashboard | Implemented (local-only) | Dashboard accepts API token after 401 and stores it in tab-scoped session storage |
| WAV transcription adapter | Implemented (optional runtime) | Bounded mono 16 kHz PCM WAV endpoint; actual faster-whisper inference needs host verification |

## Vendored upstreams (runtime status per row)

| Component | Status | Remaining work |
|---|---|---|
| OpenHands SDK | Source vendored; isolation layer implemented and runtime-tested (`code.run`, `code.apply_diff`, `git.commit`, `git.push`); the OpenHands agent loop itself is not wired | An LLM-backed agent inside the code worker image (External: needs a model and credentials) |
| Browser Use | Source vendored; Playwright browser worker implemented and runtime-tested in containers (`browser.read/submit_form/upload`); Browser Use agent loop not wired | LLM-driven navigation (External) |
| openWakeWord | Integrated (`wakeword.py`, pre-trained `hey_jarvis`) | Custom wake phrase training; real microphone check (External) |
| faster-whisper | Integrated (`voice.py`, streaming STT, push-to-talk) | Real microphone check (External) |
| EricTechPro/Jarvis | Isolated AGPL-3.0 reference | Separate licence review; do not merge into proprietary core without compliance review |

## Implemented governance controls

- Token-authenticated approval issuance/consumption using `JARVIS_ADMIN_TOKEN` and `JARVIS_ADMIN_PRINCIPAL`.
- Approval records are bound to the canonical action proposal and atomically consumed once by the capability registry; mismatches, expiry and replay are rejected.
- Authenticated emergency-stop activate/status/release endpoints; the stop state is persisted as a local marker file and blocks non-observe capability execution.
- Optional shared bearer authentication for general API routes; non-loopback server binding fails configuration validation without a sufficiently long API token.
- Unit tests cover API authentication configuration and unauthorized/authorized requests.
- No sensitive production capability is registered yet.

## Worker protocol details

- SQLite atomic claim of queued tasks and expired-lease recovery.
- Admin-authenticated claim, heartbeat, complete and fail endpoints.
- Worker ownership checks, lease expiry, timezone-aware deadlines, maximum runtime and step budget checks.
- Cancellation revokes active leases; a cancelled worker cannot subsequently complete the task.
- This protocol does not spawn workers or execute goals. Worker IDs are labels under one shared admin credential, not cryptographic worker identities.

## Not yet implemented

- Per-user identity, role-based authorization and user-scoped data isolation.
- Actual worker process/handler runtime, sandbox isolation, per-worker identity, runtime process termination and durable distributed queue.
- Encrypted memory, semantic retrieval and retention enforcement across derived indexes.
- Wake-word runtime, microphone capture, TTS and complete voice conversation loop.
- Compiled Tauri desktop shell (source written; GTK/WebKit dev packages needed) and real input injection on Wayland.
- Remote workers that execute tools themselves (the mTLS/envelope/lease protocol is implemented and tested).
- Backup/restore, production observability, rate limiting and penetration testing.

Source vendored ≠ dependency installed ≠ adapter implemented ≠ runtime tested. CI verifies code contracts and tests, not the user's local microphone, Chrome profile, Ollama model or external worker deployment.
