# Roadmap and release gates

Milestones are capability gates, not calendar promises. A box is checked only after implementation and automated evidence.

## M0 — Foundation
- [x] Repository structure, engineering policies and pinned upstream snapshots
- [x] FastAPI health/system API and policy-gated capability registry
- [x] CI matrix for Python 3.11 and 3.12
- [ ] Run setup and tests on the target Ubuntu machine

## M1 — Durable control plane
- [x] SQLite-persisted task intake and retrieval
- [x] Task cancellation before worker dispatch
- [x] LangGraph adapter and MCP protocol adapter
- [x] Local Ollama HTTP adapter (host runtime verification pending)
- [ ] Explicit task state-transition service, deadline enforcement and idempotency keys
- [ ] Durable event/audit log, retry policy and execution budgets

## M2 — Memory
- [x] SQLite memory with source, confidence and retention metadata
- [ ] PostgreSQL schema and migrations for multi-user deployment
- [ ] Provenance-aware semantic retrieval and retrieval evaluation
- [ ] User export, deletion, retention enforcement and backup/restore tests

## M3 — Voice and desktop
- [x] Upstream wake-word and STT sources vendored
- [ ] Audio device lifecycle, push-to-talk, wake-word and STT runtime adapters
- [ ] TTS adapter selected after licence and CPU benchmark review
- [ ] English/Hindi/Hinglish evaluation, privacy indicator and emergency stop
- [ ] Authenticated desktop HUD and screen-capture permission

## M4 — Safe computer operation
- [ ] Typed workspace filesystem tools with path confinement
- [ ] Sandboxed coding worker using OpenHands Agent Server
- [ ] Browser worker with isolated profile, domain allowlist and approval gates
- [ ] Tool audit, kill switch, secret isolation and adversarial regression suite

## M5 — Agent network
- [ ] Worker protocol, signed identity and capability registration
- [ ] Heartbeats, leases, durable queue, retries and dead-letter handling
- [ ] mTLS remote workers, per-node policy and revocation
- [ ] End-to-end distributed failure and recovery tests

## M6 — Adaptive workflows
- [ ] Feedback capture and failure taxonomy
- [ ] Candidate improvement proposals, never self-authorized privilege changes
- [ ] Isolated evaluation, security and regression tests
- [ ] Human-reviewed, versioned release and tested rollback

## Release definition

A production release requires all relevant gates above, a security review, backup/restore evidence, deployment observability, operator runbooks, licence review for every dependency, and tests against the actual target hardware and external services. A source repository being vendored is not proof that its runtime is integrated. No milestone implies AGI.
