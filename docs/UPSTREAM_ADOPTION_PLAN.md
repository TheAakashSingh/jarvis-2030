# Upstream Adoption Plan and Provenance

Updated: 2026-11-28

## Source checkouts

Seven upstream repositories are now pinned as Git submodules under `upstream/`. They are independent source checkouts, not source files copied into JARVIS Core. Exact commit IDs and licenses are recorded in [UPSTREAM_LOCK.md](UPSTREAM_LOCK.md).

## Selected upstream projects

| Project | License | Why selected | Integration boundary |
|---|---|---|---|
| [EricTechPro/Jarvis](https://github.com/EricTechPro/jarvis) | AGPL-3.0 | Desktop UX, screen grounding, visual interaction and second-brain patterns | Optional isolated desktop reference; no source copied into core. AGPL obligations require deliberate review before distribution. |
| [OpenHands Software Agent SDK](https://github.com/OpenHands/software-agent-sdk) | MIT | Coding agent, tools, workspaces and remote Agent Server | Isolated coding worker; no direct host access. |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT | Browser research and web interaction | Isolated browser worker with dedicated profile, download restrictions and approvals. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT | Stateful multi-step and multi-agent orchestration | Supervisor engine behind JARVIS-owned task/policy contracts. |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT | Tool/resource interoperability | Typed tool fabric; JARVIS remains authorization authority. |
| [openWakeWord](https://github.com/dscripka/openWakeWord) | Apache-2.0 | Local wake-word detection | Local voice input adapter. |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT | Speech-to-text | Local STT adapter; benchmark CPU settings. |

Ollama is installed as a runtime, not cloned. Playwright is used as a package/browser runtime rather than cloning its full browser-engine source. OpenJarvis remains a reference rather than a second assistant codebase.

## Integrated architecture

- JARVIS Core owns identity, durable tasks, memory, model routing, permissions, audit, agent registry and result verification.
- LangGraph owns graph execution, but every tool call must pass JARVIS policy.
- OpenHands runs as a coding worker in an ephemeral container/worktree.
- Browser Use runs in a dedicated Chrome/Chromium profile with isolated credentials and network policy.
- MCP connects tools through typed schemas and least-privilege server identities.
- openWakeWord → faster-whisper → JARVIS supervisor → TTS forms the voice pipeline.
- EricTechPro/Jarvis remains an optional isolated AGPL desktop reference until a conscious licensing decision is made.

## Current state

The source repositories are pinned as submodules. This is source acquisition, not proof that the agents are wired or usable. Existing JARVIS code currently provides FastAPI control plane, basic Ollama adapter, SQLite memory, read-only system health, a fail-closed policy evaluator and a planning-only LangGraph adapter.

Still to implement and test: durable task queue, real graph dispatch, MCP registry/execution, OpenHands worker, Browser Use/Chrome worker, voice loop, Tauri desktop shell, PostgreSQL/pgvector memory, remote worker identity/mTLS and safe self-improvement.

## Integration gates

1. Establish submodule and license provenance.
2. Implement durable task lifecycle, cancellation, idempotency and budgets.
3. Add typed MCP registry and audit events.
4. Deploy browser and coding workers in isolated containers.
5. Integrate local voice with visible mic state and emergency stop.
6. Migrate memory with provenance, retention, encryption and backup/restore.
7. Add remote workers with mTLS, leases, heartbeats and revocation.
8. Allow self-improvement only through proposal → isolated evaluation → human approval → versioned release/rollback.
