# JARVIS 2030

A hybrid, local-first, cloud-assisted and distributed personal AI platform. JARVIS owns orchestration, identity, permissions, memory lifecycle, tool registry and verification. External projects are optional capability providers—not the system's source of truth.

> **Status:** Foundation / early development. This is not a finished autonomous agent or AGI system.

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

Docker:
```bash
cp .env.example .env
docker compose up --build
```
The API is bound to host loopback and stores SQLite data in a named volume. For Docker-to-host Ollama access, Ollama must listen on an address reachable from the Docker bridge; do not expose its port to untrusted networks. Running the API directly on the host is simpler for local-only Ollama.

## Safety
Permission tiers: T0 Observe, T1 Operate, T2 Modify, T3 Privileged, T4 Critical. The initial API exposes no arbitrary shell endpoint. Its policy evaluator is not yet a complete authorization system. Never run as root or expose directly to the public internet. See [Security](docs/SECURITY.md) and [Threat Model](docs/THREAT_MODEL.md).

## Open-source integration policy
| Project | Intended role | Current state |
|---|---|---|
| [EricTechPro/Jarvis](https://github.com/EricTechPro/jarvis) | Desktop UX and screen interaction | Audit source and AGPL-3.0 obligations before reuse |
| [OpenHands SDK](https://github.com/OpenHands/software-agent-sdk) | Isolated coding agent | Evaluated; worker not deployed |
| [LangGraph](https://github.com/langchain-ai/langgraph) | Stateful orchestration | Optional planning-only adapter |
| [Browser Use](https://github.com/browser-use/browser-use) | Browser worker | Evaluated; sandbox not deployed |
| [OpenVoiceOS](https://github.com/OpenVoiceOS/OpenVoiceOS) | Voice ecosystem | Evaluate components |
| [openWakeWord](https://github.com/dscripka/openWakeWord) | Wake-word detection | Candidate |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Speech-to-text | Candidate |
| [Ollama](https://github.com/ollama/ollama) | Local inference | Basic adapter implemented |
| [MCP](https://github.com/modelcontextprotocol) | Tool interoperability | Planned |

**Provenance:** no upstream application source has been cloned or merged yet. The projects are selected integration candidates, not operational features. See [Upstream Adoption Plan](docs/UPSTREAM_ADOPTION_PLAN.md), [Integration policy](docs/INTEGRATIONS.md) and [License decision](docs/LICENSE_DECISION.md).

## Development
```bash
pip install -e ".[dev]"
ruff check .
pytest
```

See [Runbook](docs/RUNBOOK.md), [Architecture](docs/ARCHITECTURE.md), [Roadmap](docs/ROADMAP.md), [Integration status](docs/INTEGRATION_STATUS.md) and [Contributing](CONTRIBUTING.md).

## Known limitations
No production authentication, encrypted memory, semantic retrieval, durable task queue, MCP dispatch, OpenHands/Browser Use workers, desktop integration, voice pipeline, distributed agents or unrestricted computer control yet. These require separate implementation, approvals and testing.
