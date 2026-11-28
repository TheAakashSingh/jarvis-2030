# Integration Status

Updated: 2026-11-28

**Upstream provenance:** No upstream application source code has been cloned, vendored or merged. Only JARVIS-authored foundation code and dependency references exist at this stage. See [UPSTREAM_ADOPTION_PLAN.md](UPSTREAM_ADOPTION_PLAN.md) for selected projects, licenses, boundaries and adoption sequence.

| Component | Status | Notes |
|---|---|---|
| FastAPI control plane | Implemented (foundation) | Health, system, task acceptance and policy evaluation |
| Read-only system health tool | Implemented (basic) | CPU, memory, root disk and platform snapshot via psutil |
| Ollama adapter | Implemented (basic) | Non-streaming generation; requires local Ollama |
| SQLite memory | Implemented (basic) | Provenance fields and text search; no embeddings/encryption |
| LangGraph | Optional adapter implemented | Planning-only graph; no tool dispatch |
| MCP | Planned | Registry and permission-aware client/server adapters not wired |
| OpenHands | Evaluated / planned | Isolated coding worker not deployed |
| Browser Use | Evaluated / planned | Isolated browser worker not deployed |
| Desktop Tauri | Evaluated / planned | Upstream code/license audit and UI integration pending |
| Voice (wake/STT/TTS) | Planned | Existing local project needs source audit and migration |
| Distributed agents | Planned | Identity, mTLS, leases and durable queue pending |
| PostgreSQL/pgvector | Planned | SQLite is the current local MVP store |

Implemented means code exists; it does not imply production readiness. See CI and release notes for validation evidence.
