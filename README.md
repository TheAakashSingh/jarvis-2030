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
  core-api/            # FastAPI control plane
  model-router/        # Provider selection and policy
  orchestrator/        # Task planning and agent lifecycle
  memory/              # Memory contracts
  execution/            # Tool policy and execution boundaries
agents/                # Specialized agent adapters
integrations/           # MCP, GitHub, browser, voice and desktop
infrastructure/        # Docker, database and observability
security/              # Permission tiers, policy and threat model
evaluations/            # Capability and regression evaluations
docs/                   # Architecture, roadmap and ADRs
tests/                  # Cross-service tests
```

## Quick start
Requirements: Python 3.11+ (3.12 recommended), Docker Engine with Compose plugin (optional).

```bash
cp .env.example .env
docker compose up --build
```

Core API: http://localhost:8000  
OpenAPI: http://localhost:8000/docs  
Health: http://localhost:8000/health

Local development:
```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

## Safety model
- T0 Observe: allowlisted read-only inspection.
- T1 Operate: approved applications and files in designated workspace.
- T2 Modify: code/dependencies inside isolated workspaces.
- T3 Privileged: service configuration, SSH and non-production deployment; approval-gated.
- T4 Critical: production release, destructive data, financial actions and privilege changes; explicit per-action human approval.

The initial API exposes no arbitrary shell endpoint. Never run as root or expose directly to the public internet. See [Security](docs/SECURITY.md).

## Integrations under evaluation

| Project | Potential capability | Posture |
|---|---|---|
| [EricTechPro/Jarvis](https://github.com/EricTechPro/jarvis) | Tauri desktop, screen interaction, notes context | Audit code and AGPL-3.0 obligations before reuse |
| [OpenHands SDK](https://github.com/OpenHands/software-agent-sdk) | Software engineering agents | Isolated adapter / separate environment |
| [LangGraph](https://github.com/langchain-ai/langgraph) | Stateful orchestration | Candidate behind JARVIS-owned contracts |
| [Browser Use](https://github.com/browser-use/browser-use) | Browser automation | Sandboxed browser worker |
| [OpenVoiceOS](https://github.com/OpenVoiceOS/OpenVoiceOS) | Voice ecosystem | Evaluate components |
| [openWakeWord](https://github.com/dscripka/openWakeWord) | Wake-word detection | Candidate local perception component |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Speech-to-text | Candidate local STT component |
| [Ollama](https://github.com/ollama/ollama) | Local model inference | Local model runtime adapter |
| [Model Context Protocol](https://github.com/modelcontextprotocol) | Tool/context interoperability | Preferred integration standard where suitable |

Do not copy third-party code until license, provenance, security, compatibility and maintenance are reviewed. See [Integration policy](docs/INTEGRATIONS.md).

## Development
```bash
pip install -e ".[dev]"
ruff check .
pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [Architecture](docs/ARCHITECTURE.md), [Roadmap](docs/ROADMAP.md) and [ADRs](docs/adr/).

## Current limitations
This foundation does not yet implement autonomous computer control, production-grade multi-agent execution, long-term memory retrieval, wake-word voice interaction, cloud credentials or AGI. Those capabilities must be added behind tested interfaces and explicit permission policies.
