# JARVIS 2030

A hybrid, local-first, cloud-assisted and distributed personal AI platform. JARVIS owns orchestration, identity, permissions, memory lifecycle, tool registry and verification. External projects are isolated capability providers—not the system's source of truth.

> **Status:** Foundation / early development. Selected upstream source repositories are pinned as Git submodules; agent execution is not yet fully integrated. This is not a finished autonomous agent or AGI system.

## Clone the complete workspace

```bash
git clone --recurse-submodules https://github.com/TheAakashSingh/jarvis-2030.git
cd jarvis-2030
git submodule status
```

For an existing clone: `git submodule update --init --recursive`.

Pinned sources live under `upstream/`. See [Upstream lock](docs/UPSTREAM_LOCK.md) for exact revisions, licenses and boundaries. The EricTechPro/Jarvis AGPL-3.0 source is kept isolated as an optional reference; do not combine it into a distributed proprietary product without reviewing AGPL obligations.

## Design goals
- Model- and provider-independent orchestration.
- Local-first handling for private and lightweight workloads; cloud routing only under explicit policy.
- Stateful task lifecycle: perceive → understand → plan → delegate → execute → verify → learn.
- Persistent, provenance-aware memory.
- Pluggable agents and tools using narrow contracts (MCP where suitable).
- Human approval for privileged, destructive, financial and production actions.
- Observable, testable and recoverable execution.

## Quick start
Requirements: Python 3.11+ (3.12 recommended).

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

API: http://127.0.0.1:8000 · OpenAPI: http://127.0.0.1:8000/docs

Optional local model:
```bash
ollama serve
ollama pull qwen2.5:3b
```
Call `POST /v1/models/ollama/generate`. Local memory is stored in `./data/jarvis.db`.

## Current API
- `GET /health` — liveness.
- `GET /v1/system` — runtime capability status.
- `GET /v1/tools` — currently registered tool list.
- `GET /v1/tools/system.health` — allowlisted read-only CPU, memory, disk and platform snapshot.
- `POST /v1/tasks` — accepts a goal for planning; does not dispatch agents.
- `POST /v1/policy/evaluate` — evaluates the initial permission tier policy.
- `POST /v1/models/ollama/generate` — local Ollama generation.
- `POST /v1/memory` and `GET /v1/memory` — local SQLite memory write and text search.

## Upstream integration status
| Project | Source | Runtime |
|---|---|---|
| EricTechPro/Jarvis | Pinned optional AGPL submodule | Isolated reference only |
| OpenHands SDK | Pinned MIT submodule | Worker not wired |
| Browser Use | Pinned MIT submodule | Worker not wired |
| LangGraph | Pinned MIT submodule + optional adapter | Planning only |
| MCP Python SDK | Pinned MIT submodule | Registry not wired |
| openWakeWord | Pinned Apache-2.0 submodule | Voice not wired |
| faster-whisper | Pinned MIT submodule | STT not wired |

Ollama is a runtime, not a submodule. Playwright is consumed as a package/browser runtime rather than cloning its full source tree. See [Upstream adoption plan](docs/UPSTREAM_ADOPTION_PLAN.md).

## Safety
Permission tiers: T0 Observe, T1 Operate, T2 Modify, T3 Privileged, T4 Critical. The initial API exposes no arbitrary shell endpoint. Its policy evaluator is not yet a complete authorization system. Never run as root or expose directly to the public internet. See [Security](docs/SECURITY.md) and [Threat Model](docs/THREAT_MODEL.md).

## Development
```bash
pip install -e ".[dev]"
ruff check .
pytest
```

See [Runbook](docs/RUNBOOK.md), [Architecture](docs/ARCHITECTURE.md), [Roadmap](docs/ROADMAP.md), [Integration status](docs/INTEGRATION_STATUS.md) and [Contributing](CONTRIBUTING.md).

## Known limitations
No production authentication, encrypted memory, semantic retrieval, durable task queue, MCP dispatch, OpenHands/Browser Use workers, desktop integration, voice pipeline, distributed agents or unrestricted computer control yet. These require separate implementation, approvals and testing.
