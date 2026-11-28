# Upstream Adoption Plan and Provenance

Updated: 2026-11-28

## Important provenance statement

**No upstream repository's application source code has been cloned, vendored, or merged into JARVIS 2030 as of this revision.** The current implementation is a JARVIS-authored foundation: FastAPI endpoints, an Ollama HTTP adapter, SQLite memory, a read-only system-health tool, a fail-closed policy evaluator, a planning-only LangGraph adapter, tests, Docker configuration and CI.

The projects below have been inspected at repository/README/license level to identify suitable boundaries. A project being listed here does not mean its code is installed, running, or integrated. Dependency declarations and our own adapter code are not equivalent to merging an upstream application.

## Selected capability sources

| Upstream project | License observed | Intended JARVIS role | Adoption decision |
|---|---|---|---|
| [EricTechPro/Jarvis](https://github.com/EricTechPro/jarvis) | AGPL-3.0 | Tauri desktop experience, screen grounding, pointing/clicking patterns, second-brain UX | Reuse concepts first. Do not copy source until AGPL obligations and product distribution model are reviewed. Prefer a separately maintained desktop client or independent reimplementation of compatible ideas. |
| [OpenHands Software Agent SDK](https://github.com/OpenHands/software-agent-sdk) | MIT | Coding/development worker for repo analysis, implementation and tests | Adopt as an isolated coding worker; not as JARVIS supervisor or security authority. |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT | Browser research and Chrome/web workflows | Adopt behind a browser-worker boundary with a dedicated profile, download controls, domain policy and approval for authenticated or write actions. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT | Stateful task graph, retries, branching and supervisor workflows | Use as an orchestration engine behind JARVIS-owned task and permission contracts. The current adapter is planning-only. |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT | Standard tool/resource/prompt connections | Adopt for tool interoperability. JARVIS must still own allowlists, schemas, approval, audit and credential scope. |
| [Ollama](https://github.com/ollama/ollama) | MIT | Local model runtime | Keep as local provider; model selection and quality depend on available RAM/CPU and task. |
| [openWakeWord](https://github.com/dscripka/openWakeWord) | Apache-2.0 | Local wake-word detection | Adopt as a voice input component after microphone/CPU tests. |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT | Speech-to-text | Adopt as an STT option; benchmark CPU quantization and model sizes on target hardware. |
| [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) | Apache-2.0 | Reference for local-device personal AI, evaluation and local-first design | Evaluate selected patterns; do not merge a second full assistant stack into the core. |
| [Playwright](https://github.com/microsoft/playwright) | Apache-2.0 | Browser automation substrate and deterministic browser tests | Use for controlled browser testing and automation where it fits; Browser Use can sit above it. |

Licenses are based on the upstream LICENSE files/metadata inspected during this review. Re-check the exact pinned commit, transitive dependencies, model licenses and asset licenses before distributing a combined product. This is engineering guidance, not legal advice.

## Proposed integrated runtime

- **JARVIS Core (ours):** identity, task/event state, memory lifecycle, model routing, agent registry, permissions, audit, verification and user preferences.
- **Supervisor:** LangGraph executes the state machine; it cannot bypass JARVIS policy.
- **Specialist workers:** coding (OpenHands), browser (Browser Use/Playwright), research, system observer and document worker. Each has a manifest, narrow capabilities, timeout, budget, cancellation and evidence output.
- **Tool fabric:** MCP clients/servers for GitHub, filesystem, browser, research and approved business integrations.
- **Desktop:** build a JARVIS-owned desktop shell; evaluate EricTechPro's Tauri UX and screen-grounding concepts. Do not transplant AGPL code without a license decision.
- **Voice:** openWakeWord → STT (faster-whisper) → supervisor → TTS. Support English/Hindi/Hinglish; voice input alone never authorizes high-risk actions.
- **Local/cloud model router:** Ollama for small/private tasks; cloud models only for explicitly permitted tasks with data classification, provider controls and cost limits.
- **Distributed workers:** authenticated worker registration, mTLS, leases, heartbeats, queue, retry/cancel, revocation and per-node policy.

## Integration order and acceptance gates

1. **Core orchestration:** durable tasks/events, state transitions, task IDs, cancellation, deadlines, idempotency and verifiable outputs.
2. **MCP registry:** register tools with typed schemas and least-privilege scopes; test malformed input, prompt injection and tool failure.
3. **Browser worker:** isolated Chrome profile; read-only research first; screenshots and citations; then user-approved clicks/forms. No production credentials in early tests.
4. **Coding worker:** OpenHands in an ephemeral container/worktree, no host secrets, limited network, branch-only changes, tests and diff review.
5. **Voice/desktop:** wake-word, STT/TTS, push-to-talk fallback, visible listening indicator, screen capture consent and emergency stop.
6. **Memory:** PostgreSQL migrations, provenance, retention/deletion, backup/restore, semantic retrieval evaluation and encryption.
7. **Distributed agents:** mTLS, capability leases, budgets, retries, cancellation and dead-letter queue.
8. **Self-improvement:** propose changes, run isolated evaluations/security/regression tests, require human release approval and rollback.

## What is operational today

- FastAPI health/system/task-acceptance endpoints.
- One allowlisted read-only system-health endpoint.
- Basic non-streaming Ollama generation adapter.
- SQLite memory write and text search.
- Policy evaluator that denies write/privileged tiers.
- Optional LangGraph planning graph that does not call tools.
- Docker baseline and CI for Python 3.11/3.12.

## What is not operational yet

No source from the projects above is merged. There is no working multi-agent delegation, MCP tool dispatch, Chrome control, OpenHands worker, voice pipeline, Tauri desktop, cloud model router, durable queue, remote agent network or autonomous self-development. These are planned integrations, not current features.

## Hardware-aware note

The known development machine is an Intel i5-8365U, 14 GiB RAM and CPU-only. Start with small quantized local models and one worker at a time. Browser automation and coding agents should be remote or containerized only after resource and security tests. Do not attempt to run multiple large local models concurrently on this machine.
