# Roadmap

Milestones are capability gates, not calendar promises.

## M0 — Foundation (current)
- [x] Repository structure and engineering policies
- [x] FastAPI health/system/task-acceptance API
- [x] Docker hardening baseline
- [x] CI and smoke tests
- [ ] Run setup and tests on target Ubuntu machine

## M1 — Core orchestration
- [ ] Persistent task and event model
- [ ] Model-provider interface and local Ollama adapter
- [ ] Task graph and state transitions
- [ ] Cancellation, deadlines, budgets and idempotency
- [ ] LangGraph evaluation behind JARVIS-owned contracts

## M2 — Memory
- [ ] PostgreSQL schema and migrations
- [ ] Provenance-aware episodic and semantic memory
- [ ] Retrieval evaluation and retention policy
- [ ] Export, delete and backup/restore workflows

## M3 — Voice and desktop
- [ ] Wake-word adapter
- [ ] STT/TTS adapters and English/Hindi/Hinglish tests
- [ ] Desktop HUD and authenticated local API
- [ ] Screen context with privacy indicator and capture permission

## M4 — Safe computer operation
- [ ] Typed filesystem tools in a designated workspace
- [ ] Read-only system health tools
- [ ] Browser worker sandbox and approval-aware actions
- [ ] Tool audit, kill switch and regression suite

## M5 — Agent network
- [ ] Coding, research, browser and system agents
- [ ] Capability registry, heartbeat and leases
- [ ] Durable queue, retries, cancellation and dead-letter handling
- [ ] mTLS remote workers and per-node policy

## M6 — Adaptive workflows
- [ ] Feedback capture and failure taxonomy
- [ ] Candidate improvement proposals
- [ ] Isolated evaluation, security and regression tests
- [ ] Human-reviewed, versioned release and rollback

## Long-term research
Multimodal grounding, long-horizon planning, distributed resilience and general-purpose task competence require separate benchmarks. No milestone implies AGI.
