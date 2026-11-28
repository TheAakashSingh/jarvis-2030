# Vendored upstream source snapshots

The directories under `upstream/` are source snapshots copied from the exact
commits listed below. Each upstream's own licence and notice files are retained.
They are vendored source, not proof of runtime integration or production readiness.

| Component | Source | Commit | Licence |
|---|---|---|---|
| Optional desktop reference | https://github.com/EricTechPro/jarvis | af7465f849d64f9bfffef4519e50ca0d4670e23e | AGPL-3.0 |
| Coding agent SDK | https://github.com/OpenHands/software-agent-sdk | cf8158bc25f5552c50ad131a5f0ce2dbc297789b | MIT |
| Browser automation | https://github.com/browser-use/browser-use | 456ff150afb8fd09fc32db1a0d4d64bd85c505cd | MIT |
| Stateful orchestration | https://github.com/langchain-ai/langgraph | 3e3dbd42c5329dd404669ccd923c005c814bee3a | MIT |
| MCP Python SDK | https://github.com/modelcontextprotocol/python-sdk | 77001c96f9507be0f4d009b83210a384a5e08bda | MIT |
| Wake-word engine | https://github.com/dscripka/openWakeWord | 368c03716d1e92591906a84949bc477f3a834455 | Apache-2.0 |
| Speech-to-text | https://github.com/SYSTRAN/faster-whisper | 6cb639e70786aea42b9233006ae60eaf07190bdb | MIT |

**Important:** EricTechPro/Jarvis is AGPL-3.0 and remains in its own directory.
Do not assume directory separation removes AGPL obligations. Obtain legal review
before distributing a combined product. This repository's core remains under
its own licence; third-party components retain their respective licences.

Vendoring source does not wire it into JARVIS Core. Each component still needs
an adapter, dependency isolation, security review, contract tests and runtime
verification. Re-run the import workflow only after reviewing upstream changes
and licence notices.
