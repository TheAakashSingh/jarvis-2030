# Integration and Open-Source Policy

Integrations must sit behind JARVIS-owned interfaces. Prefer calling a project as a separately version-pinned service or dependency over copying source code.

Before adoption, record repository URL, exact commit/tag, license, maintainer activity, supported runtimes, dependency footprint, security advisories, data flows, permission model, test coverage and replacement plan.

## Candidate matrix
| Candidate | Capability | Proposed boundary | Review notes |
|---|---|---|---|
| EricTechPro/Jarvis | Desktop UI, screen interaction, notes context | Desktop adapter / UX reference | AGPL-3.0; conduct license review before copying or distributing modified code |
| OpenHands SDK | Coding agent | Isolated coding worker | Pin versions; separate environment and workspace |
| LangGraph | Stateful orchestration | Orchestrator implementation | JARVIS retains task and policy contracts |
| Browser Use | Browser automation | Isolated browser worker | Browser session, downloads and network must be sandboxed |
| OpenVoiceOS | Voice ecosystem | Optional voice adapter | Evaluate modular components |
| openWakeWord | Wake word | Local perception adapter | Verify supported Python/runtime versions |
| faster-whisper | Speech recognition | Local STT adapter | CPU and model-size benchmark required |
| Ollama | Local inference | Model provider adapter | Validate model capability, memory and context budget |
| MCP | Tool/context protocol | Integration boundary | Treat tool descriptions and results as untrusted input |

## Rules
1. Do not vendor a full upstream repository by default.
2. Do not mix dependencies into the core API unless required.
3. Pin exact versions and hashes for production deployments.
4. Preserve upstream attribution and license notices.
5. Isolate adapters with conflicting runtime requirements.
6. Test timeout, cancellation, malformed output and failure recovery.
7. Record provider data handling and retention before sending user content.
8. Never give an adapter broad permissions merely because its upstream project supports them.
