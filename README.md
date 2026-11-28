# JARVIS 2030

A hybrid, local-first, cloud-assisted and distributed personal AI platform. JARVIS owns orchestration, identity, permissions, memory lifecycle, tool registry and verification. External projects are optional capability providers—not the system's source of truth.

> **Status:** Foundation / early development. This repository is a scaffold and reference implementation, not a finished autonomous agent or AGI system.

## Design goals
- Model- and provider-independent orchestration.
- Local-first handling for private and lightweight workloads; cloud routing only under explicit policy.
- Stateful task lifecycle: perceive → understand → plan → delegate → execute → verify → learn.
- Persistent, provenance-aware memory.
- Pluggable agents and tools using narrow contracts (MCP where suitable).
- Human approval for privileged, destructive, financial and production actions.
- Observable, testable and recoverable execution.

## Layout
```text
apps/                  # Desktop UI, dashboard and client apps
services/
  core-api/            # FastAPI control plane, Ollama adapter and local memory
  model-router/        # Provider selection and policy
  orchestrator/        # Task planning and agent lifecycle
  memory/              # Memory contracts and storage plan
  execution/           # Tool policy and execution boundaries
agents/                # Specialized agent adapters
integrations/           # MCP, GitHub, browser, voice and desktop
infrastructure/        # Docker, database and observability
security/              # Permission tiers, policy and threat model
evaluations/            # Capability and regression evaluations
docs/                   # Architecture, roadmap, runbook and ADRs
tests/                  # API, policy and memory tests
```

## Quick start
Requirements: Python 3.11+ (3.12 recommended).

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

API: http://127.0.0.1:8000  
OpenAPI: http://127.0.0.1:8000/docs  
Health: http://127.0.0.1:8000/health

Optional local model:
```bash
ollama serve
ollama pull qwen2.5:3b
```
Then call `POST /v1/models/ollama/generate`. Local memory is stored in `./data/jarvis.db`.

Docker:
```bash
cp .env.example .env
docker compose up --build
```
The Compose API is bound to host loopback and stores its SQLite database in a named volume. For Docker-to-host Ollama access, Ollama must listen on an address reachable from the Docker bridge; do not expose its port to untrusted networks. Running the API directly on the host is simpler for local-only Ollama setups.

## Safety model
- T0 Observe: allowlisted read-only inspection.
- T1 Operate: approved applications and files in designated workspace.
- T2 Modify: code/dependencies inside isolated workspaces.
- T3 Privileged: service configuration, SSH and non-production deployment; approval-gated.
- T4 Critical: production release, destructive data, financial actions and privilege changes; explicit per-action human approval.

The initial API exposes no arbitrary shell endpoint. Its policy evaluator is not yet a complete authorization system. Never run as root or expose directly to the public internet. See [Security](docs/SECURITY.md).

## Integrations under evaluation
| Project | Potential capability | Posture |
|---|---|---|
| [EricTechPro/Jarvis](https://github.com/EricTechPro/jarvis) | Tauri desktop, screen interaction, notes context | Audit code and AGPL-3.0 obligations before reuse |
| [OpenHands SDK](https://github.com/OpenHands/software-agent-sdk) | Software engineering agents | Isolated adapter / separate environment |
| [LangGraph](https://github.com/langchain-ai/langgraph) | Stateful orchestration | Optional planning adapter; JARVIS retains contracts |
| [Browser Use](https://github.com/browser-use/browser-use) | Browser automation | Sandboxed browser worker |
| [OpenVoiceOS](https://github.com/OpenVoiceOS/OpenVoiceOS) | Voice ecosystem | Evaluate components |
| [openWakeWord](https://github.com/dscripka/openWakeWord) | Wake-word detection | Candidate local perception component |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Speech-to-text | Candidate local STT component |
| [Ollama](https://github.com/ollama/ollama) | Local model inference | Basic provider adapter implemented |
| [Model Context Protocol](https://github.com/modelcontextprotocol) | Tool/context interoperability | Planned integration boundary |

Do not copy third-party code until license, provenance, security, compatibility and maintenance are reviewed. See [Integration policy](docs/INTEGRATIONS.md).

## Development
```bash
pip install -e ".[dev]"
ruff check .
pytest
```

See [Runbook](docs/RUNBOOK.md), [Architecture](docs/ARCHITECTURE.md), [Roadmap](docs/ROADMAP.md), [Integration status](docs/INTEGRATION_STATUS.md) and [Contributing](CONTRIBUTING.md).

## Current limitations
The current release includes task acceptance (not durable task execution), basic Ollama generation, local SQLite memory with text search, a policy evaluator and an optional planning-only LangGraph graph. It does not yet include production authentication, encrypted memory, semantic retrieval, autonomous computer control, MCP dispatch, OpenHands/Browser Use workers, wake-word voice interaction, distributed agents or AGI. These require separate implementation and validation.
