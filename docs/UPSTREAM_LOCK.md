# Pinned upstream source revisions

These repositories are tracked as Git submodules. They are **not copied into JARVIS Core**, installed automatically, or enabled at runtime. The pinned commits make source review reproducible. Each submodule retains its own upstream LICENSE and notices.

| Capability | Local path | Upstream | Pinned commit | License | Intended boundary |
|---|---|---|---|---|---|
| Optional desktop UX/screen interaction reference | `upstream/desktop/erictechpro-jarvis` | [EricTechPro/jarvis](https://github.com/EricTechPro/jarvis) | `af7465f849d64f9bfffef4519e50ca0d4670e23e` | AGPL-3.0 | Optional desktop UX/screen interaction reference; isolated, not imported into core. |
| Coding agent runtime candidate | `upstream/agents/openhands-sdk` | [OpenHands/software-agent-sdk](https://github.com/OpenHands/software-agent-sdk) | `cf8158bc25f5552c50ad131a5f0ce2dbc297789b` | MIT | Coding agent runtime candidate; run as isolated worker. |
| Browser agent candidate | `upstream/browser/browser-use` | [browser-use/browser-use](https://github.com/browser-use/browser-use) | `456ff150afb8fd09fc32db1a0d4d64bd85c505cd` | MIT | Browser agent candidate; isolate browser profile and actions. |
| Stateful orchestration engine | `upstream/orchestration/langgraph` | [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph) | `3e3dbd42c5329dd404669ccd923c005c814bee3a` | MIT | Stateful orchestration engine; JARVIS retains policy and task contracts. |
| Tool/resource protocol SDK | `upstream/protocols/mcp-python-sdk` | [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) | `77001c96f9507be0f4d009b83210a384a5e08bda` | MIT | Tool/resource protocol SDK; JARVIS owns authorization and audit. |
| Local wake-word engine candidate. | `upstream/voice/openwakeword` | [dscripka/openWakeWord](https://github.com/dscripka/openWakeWord) | `368c03716d1e92591906a84949bc477f3a834455` | Apache-2.0 | Local wake-word engine candidate. |
| Local speech-to-text engine candidate. | `upstream/voice/faster-whisper` | [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) | `6cb639e70786aea42b9233006ae60eaf07190bdb` | MIT | Local speech-to-text engine candidate. |

## Clone the selected source

```bash
git clone --recurse-submodules https://github.com/TheAakashSingh/jarvis-2030.git
cd jarvis-2030
git submodule status
```

If the parent repository is already cloned:

```bash
git submodule update --init --recursive
```

To inspect one upstream, enter its path and read its own README, LICENSE, SECURITY policy, package metadata and changelog. Do not run upstream install scripts as root.

## Runtime integrations are separate work

A submodule is a pinned source checkout, not a working integration. The next engineering work is to wrap each selected capability behind JARVIS-owned interfaces, pin installable package versions, run it in an isolated worker, add contract tests and record runtime verification.

- OpenHands: separate coding worker / Agent Server; no host credentials or unrestricted host filesystem.
- Browser Use: separate browser worker; dedicated profile, domain policy, controlled downloads and explicit approval for authenticated writes.
- LangGraph: task graph only; all tool calls pass through JARVIS policy.
- MCP: typed server/client adapters; remote servers are untrusted and least-privileged.
- openWakeWord + faster-whisper: local audio pipeline with visible microphone state and push-to-talk fallback.
- EricTechPro/Jarvis: optional AGPL-3.0 desktop reference, kept isolated. Do not combine its source into a distributed proprietary build without a deliberate AGPL compliance/legal decision.

## Deliberately not cloned

- Ollama: install the runtime binary and pull model weights; cloning its Go server source does not help the Python JARVIS application.
- Playwright: use the maintained package/browser binaries for automation and tests; the upstream browser-engine source tree is not needed.
- OpenJarvis: architecture/evaluation reference only; another full assistant stack would duplicate JARVIS ownership.

Recheck upstream revisions, transitive dependencies, model weights and asset licenses before each release. This is an engineering provenance record, not legal advice.
