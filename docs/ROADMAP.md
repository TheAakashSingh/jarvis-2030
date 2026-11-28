# JARVIS 2030 release roadmap

The product decisions are locked in [Final Architecture](FINAL_ARCHITECTURE.md): complete scope, hybrid infrastructure, desktop + web interfaces, and approval for sensitive actions. Milestones are capability gates, not calendar promises.

## M0 — Repository and control-plane foundation
- [x] Repository structure, engineering policies and pinned upstream snapshots
- [x] FastAPI health/system API and policy-gated capability registry
- [x] CI matrix for Python 3.11 and 3.12
- [x] SQLite-persisted task intake, retrieval and pre-dispatch cancellation
- [ ] CI green on both supported Python versions
- [ ] Target Ubuntu install and smoke-test evidence

## M1 — Durable orchestration and governance
- [x] LangGraph adapter and MCP protocol adapter
- [x] Local Ollama HTTP adapter (host runtime verification pending)
- [x] Internal one-time approvals bound to canonical action digest and expiry
- [x] Authenticated approval issuance and consumption at a trusted boundary (single admin bearer principal; no multi-user/dual-control model yet)
- [x] Idempotent task intake and persisted deadline/runtime/step budget metadata
- [x] Local hash-chained audit event store for task and tool lifecycle events
- [x] Enforced task transition service, runtime budget enforcement and durable worker queue (SQLite; PostgreSQL queue pending)
- [ ] Retry and cancellation propagation to workers
- [x] Local emergency stop for non-observe capability execution

## M2 — Memory and data governance
- [x] SQLite memory with source, confidence and retention metadata
- [x] SQLAlchemy persistence adapter, PostgreSQL psycopg driver selection and Alembic baseline migration
- [x] Memory export and deletion endpoints with audit events
- [ ] Live PostgreSQL migration and backup/restore verification
- [ ] Provenance-aware semantic retrieval and evaluation
- [ ] Retention enforcement and backup/restore tests

## M3 — Voice and desktop
- [x] Wake-word and STT upstream sources vendored
- [x] Bounded WAV transcription API adapter with CPU-oriented faster-whisper configuration
- [ ] Audio capture lifecycle, push-to-talk and wake-word runtime
- [ ] TTS selection after licence and CPU benchmark
- [ ] English/Hindi/Hinglish tests, privacy indicator and emergency stop
- [ ] Tauri desktop shell and authenticated local API

## M4 — Safe computer operation and web
- [ ] Typed workspace filesystem tools with path confinement
- [ ] OpenHands coding worker in disposable isolated workspace
- [ ] Browser Use worker with dedicated profile, domain allowlist and approvals
- [x] Local web dashboard for task intake, tool status and memory search/create
- [ ] Web authentication, session management and CSRF protections
- [ ] Screen context and user-authorised desktop input

## M5 — Distributed workers
- [ ] Worker identity, signed capability registration and protocol versioning
- [ ] Heartbeats, leases, durable queue, retries and dead-letter handling
- [ ] mTLS remote workers, per-node policy and revocation
- [ ] End-to-end partition, replay and recovery tests

## M6 — Adaptive workflows
- [ ] Feedback capture and failure taxonomy
- [ ] Candidate improvement proposals; never self-authorized privilege changes
- [ ] Isolated evaluation, security and regression tests
- [ ] Human-reviewed, versioned release and tested rollback

## M7 — Production release
- [ ] Security review and adversarial testing
- [ ] Monitoring, alerting, backup/restore and incident runbooks
- [ ] Reproducible installers, signed updates and rollback
- [ ] End-to-end acceptance tests on actual target hardware and infrastructure
- [ ] Dependency licence and supply-chain review

## Release definition

A production release requires all relevant gates above, a security review, backup/restore evidence, deployment observability, operator runbooks, licence review for every dependency, and tests against actual target hardware and external services. Vendored source is not proof that a runtime is integrated. No milestone implies AGI.
