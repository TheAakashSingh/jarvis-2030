# Integration Status

Updated: 2026-11-28

## Source acquisition

Seven upstream repositories are pinned as Git submodules under `upstream/`. See [UPSTREAM_LOCK.md](UPSTREAM_LOCK.md) for exact commit IDs, URLs, license identifiers and roles. Submodules are source checkouts only; they are not automatically installed or running.

| Component | Status | Notes |
|---|---|---|
| FastAPI control plane | Implemented (foundation) | Health, system, task acceptance and policy evaluation |
| Read-only system health tool | Implemented (basic) | CPU, memory, root disk and platform snapshot via psutil |
| Ollama adapter | Implemented (basic) | Non-streaming generation; requires local Ollama |
| SQLite memory | Implemented (basic) | Provenance fields and text search; no embeddings/encryption |
| LangGraph | Optional planning adapter | Upstream source pinned; graph does not dispatch tools |
| OpenHands | Source pinned | Coding worker/Agent Server not wired |
| Browser Use | Source pinned | Chrome/browser worker not wired |
| MCP Python SDK | Source pinned | JARVIS MCP registry/client/server not wired |
| EricTechPro/Jarvis | Optional AGPL source pinned | Isolated desktop reference; not merged into core |
| openWakeWord | Source pinned | Wake-word runtime not wired |
| faster-whisper | Source pinned | STT runtime not wired |
| Desktop Tauri | Not integrated | Build JARVIS-owned shell after license/UX review |
| Distributed agents | Planned | Identity, mTLS, leases and durable queue pending |
| PostgreSQL/pgvector | Planned | SQLite is current local MVP store |

Source pinned ≠ dependency installed ≠ adapter implemented ≠ runtime tested. We will report these separately.
