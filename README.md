# JARVIS 2030

A hybrid, local-first, cloud-assisted and distributed personal AI platform. JARVIS owns orchestration, identity, permissions, memory lifecycle, tool registry and verification. External projects are isolated capability providers—not independent supervisors.

> **Status:** Integrated control-plane foundation. LangGraph executes policy-gated workflows and the MCP SDK exposes the same registered read-only tools. OpenHands, Browser Use and voice source are vendored but their runtime workers are not yet enabled. This is not a finished autonomous agent or AGI system.

## Clone the complete workspace

```bash
git clone https://github.com/TheAakashSingh/jarvis-2030.git
cd jarvis-2030
```

All selected upstream source snapshots are vendored under `upstream/`. See [Vendored upstreams](VENDORED_UPSTREAMS.md) for exact revisions and licences. EricTechPro/Jarvis is AGPL-3.0 and remains isolated pending licence review.

## Architecture

- **JARVIS Core API:** control plane, policy evaluator, capability registry, memory and model routing.
- **LangGraph:** stateful supervisor workflow engine; tool execution is delegated back to the JARVIS registry.
- **MCP:** standard protocol adapter exposing only the JARVIS-approved tool registry.
- **OpenHands:** planned isolated coding worker; no host shell or secrets are exposed.
- **Browser Use:** planned dedicated browser worker; authenticated writes remain approval-gated.
- **Voice:** openWakeWord + faster-whisper source is present; audio runtime and TTS are not enabled.
- **Ollama:** optional local model runtime; not a source repository.

## Quick start

Python 3.12 recommended (3.11 supported).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev,orchestration,mcp]"
ruff check .
pytest
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

API: http://127.0.0.1:8000 · OpenAPI: http://127.0.0.1:8000/docs

Optional MCP stdio server (in another terminal):
```bash
jarvis-mcp
```

Optional local model:
```bash
ollama serve
ollama pull qwen2.5:3b
```

## API

- `GET /health` — liveness.
- `GET /v1/system` — runtime stage.
- `GET /v1/agents` — truthful agent/adapter readiness.
- `GET /v1/tools` — registered tool schemas.
- `POST /v1/tools/{tool_name}/invoke` — invoke a registered tool through policy.
- `POST /v1/supervisor/execute` — run one explicitly selected tool through LangGraph and JARVIS policy.
- `POST /v1/tasks` — accepts a goal for planning; does not dispatch coding/browser workers.
- `POST /v1/policy/evaluate` — evaluate a permission proposal.
- `POST /v1/models/ollama/generate` — local Ollama generation.
- `POST /v1/memory` and `GET /v1/memory` — local SQLite memory.

Example supervisor request:
```bash
curl -X POST http://127.0.0.1:8000/v1/supervisor/execute \
  -H 'Content-Type: application/json' \
  -d '{"tool_name":"system.health","arguments":{}}'
```

## Safety boundaries

Only `system.health` and bounded `memory.search` are registered initially. No arbitrary shell, filesystem writes, browser actions, code execution or production deployment tool is exposed. The API binds to localhost by default; do not expose it publicly without authentication, authorization, TLS and audit hardening. The current policy is an initial local gate, not a production security system.

## Integration status

See [Integration Status](docs/INTEGRATION_STATUS.md), [Architecture](docs/ARCHITECTURE.md), [Security](docs/SECURITY.md), [Threat Model](docs/THREAT_MODEL.md) and [Roadmap](docs/ROADMAP.md).
