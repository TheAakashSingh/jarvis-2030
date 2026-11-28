# Integration Phase 1 — JARVIS Control Plane

## Objective

Create one authority for tool discovery, policy evaluation and workflow execution. Specialist projects must not create their own permission systems or bypass JARVIS.

## Delivered in this phase

1. A typed JARVIS capability registry with two read-only tools: `system.health` and `memory.search`.
2. LangGraph supervisor graph that calls the registry and returns structured execution status.
3. MCP stdio server exposing the exact same registry, not a second implementation of the tools.
4. Agent readiness endpoint that distinguishes integrated adapters from vendored-but-disabled workers.
5. API endpoints for tool invocation and supervisor execution.
6. Tests for allowlisted calls, unknown-tool rejection, bounded arguments and graph execution.

## Run

```bash
pip install -e ".[dev,orchestration,mcp]"
pytest
uvicorn jarvis_core.main:app --reload --app-dir services/core-api/src
```

Run MCP in a second terminal:

```bash
jarvis-mcp
```

## Verify the supervisor

```bash
curl -s http://127.0.0.1:8000/v1/agents
curl -s http://127.0.0.1:8000/v1/tools
curl -s -X POST http://127.0.0.1:8000/v1/supervisor/execute \
  -H 'Content-Type: application/json' \
  -d '{"tool_name":"system.health","arguments":{}}'
```

## Explicitly out of scope

This phase does not start OpenHands, launch Chrome, capture microphone audio, write files, run shell commands, or distribute jobs to remote machines. Those adapters need isolated execution environments and additional security/approval work before activation.
