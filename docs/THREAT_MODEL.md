# Threat Model

## Assets
- User prompts, personal memory and local documents.
- Model/provider credentials and integration tokens.
- Task plans, tool arguments, execution outputs and audit records.
- Local machine, repositories, browser profiles and remote worker nodes.

## Trust boundaries
- User-facing clients → Core API.
- Core API → model providers.
- Core API → MCP servers and agent workers.
- Agent workers → host filesystem, browser and network.
- Retrieved content → model context.

## Principal threats and mitigations
| Threat | Mitigation |
|---|---|
| Prompt injection in webpages/files | Treat retrieved content as data; policy is not overridable by tool output |
| Credential exfiltration | Secret manager, scoped tokens, redaction, egress restrictions |
| Unsafe shell or filesystem action | No arbitrary shell API; isolated workspace and typed tools |
| Confused deputy | Bind approvals to exact tool, arguments, target, scope and expiry |
| Malicious dependency | Pin versions, review provenance, scan and build in sandbox |
| Memory poisoning | Preserve source/confidence, distinguish assertions from verified facts |
| Compromised remote worker | Per-node identity, mTLS, leases, narrow capabilities and revocation |
| Denial of service | Request limits, timeouts, quotas, concurrency and output caps |
| Data leakage to cloud models | Privacy classification and explicit provider-routing policy |

## Current gaps
The foundation API has no user authentication, no encrypted memory at rest, no remote-worker identity, no MCP dispatch, no network-egress enforcement and no production-grade approval ledger. Keep it loopback-only and do not store secrets or highly sensitive personal data.
