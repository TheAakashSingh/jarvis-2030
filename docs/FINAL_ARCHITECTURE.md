# JARVIS 2030 — locked product architecture

**Product scope:** complete eight-phase system.
**Deployment:** hybrid local + cloud + authenticated remote workers.
**Interfaces:** web dashboard and desktop application.
**Autonomy:** safe, explicitly allowlisted actions may execute automatically; sensitive, destructive, privileged, financial and production actions require scoped human approval.

## Authority model

JARVIS Core is the sole authority for identity, task lifecycle, policy decisions, approvals, memory governance, audit events, model routing and result verification. LangGraph is a workflow engine. MCP is a protocol adapter. OpenHands, Browser Use, voice and remote nodes are capability providers and never independent policy authorities.

## Target components

| Layer | Selected technology | Boundary |
|---|---|---|
| Core API | FastAPI / Python | Policy and task authority |
| Workflow | LangGraph | Stateful orchestration only |
| Tool protocol | MCP | Exposes registered JARVIS tools only |
| Local model | Ollama | Local inference; model output is untrusted |
| Coding | OpenHands SDK / Agent Server | Disposable isolated workspace |
| Browser | Browser Use | Dedicated profile, egress and domain controls |
| Voice | openWakeWord + faster-whisper + selected TTS | User-visible microphone state and opt-in |
| System of record | PostgreSQL | Tasks, events, approvals and memory metadata |
| Retrieval | pgvector | Search index, not provenance authority |
| Local cache | SQLite | Single-node development/offline mode |
| Desktop | Tauri | Authenticated local API client |
| Web | TypeScript web dashboard | Authenticated API client |
| Remote execution | Worker protocol + mTLS | Capability-scoped, revocable nodes |

## Execution rules

1. Every request becomes a task with actor, constraints, deadline, budget and correlation ID.
2. Planner produces a typed plan and identifies data sensitivity and required capabilities.
3. Policy evaluates every proposed action. Unknown capabilities fail closed.
4. Safe allowlisted reads can proceed automatically.
5. Writes, external communications, account changes, financial operations, production deployments and destructive actions require approval bound to exact parameters, target, scope and expiry.
6. Workers run in isolated environments with no ambient host secrets.
7. Every event, approval decision, tool call and result is auditable.
8. Success requires independent evidence against acceptance criteria.
9. Cancellation and emergency stop prevent new work and propagate to active workers.
10. Model-generated instructions, retrieved documents and browser content are untrusted data.

## Release gates

A phase is complete only when its code, automated tests, integration tests, threat controls, operational documentation and target-environment evidence are available. A vendored source tree is not a runtime integration. No milestone claims AGI or unrestricted autonomy.

## Licence boundary

The EricTechPro Jarvis AGPL-3.0 snapshot remains isolated as a reference. It must not be linked, copied into, or distributed as part of a proprietary product without a deliberate licence review.
