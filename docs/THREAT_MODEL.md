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

## Trust-boundary diagram
```mermaid
flowchart LR
    subgraph Untrusted
        Web[Web pages, email, documents]
        Tool[Tool and model output]
    end
    subgraph Clients
        Dash[Dashboard]
        Voice[Voice client]
        Desk[Desktop shell]
    end
    subgraph Core[Core API trust boundary]
        Auth[Auth + rate limits + body caps]
        Policy[Policy and approvals]
        Reg[Tool registry]
        Queue[Task queue and leases]
        Audit[(Hash-chained audit)]
        Mem[(Memory)]
    end
    subgraph Workers[Isolated workers]
        Br[Browser worker]
        Cd[Coding worker]
        Fs[Filesystem tools]
    end
    Dash -->|bearer / session| Auth
    Voice -->|bearer| Auth
    Desk -->|bearer| Auth
    Auth --> Policy --> Reg --> Queue
    Reg --> Audit
    Queue -->|lease, mTLS in Phase 8| Workers
    Workers -->|results as untrusted data| Tool
    Web --> Tool -->|never overrides policy| Policy
    Reg --> Mem
```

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
Authentication, per-principal attribution, rate limits and body caps are implemented (ADR 0002).
Still open, tracked in `docs/TRACEABILITY.md`: browser sessions use a bearer token in
`sessionStorage` rather than an HttpOnly session with CSRF; rate limits are per process;
memory is not encrypted at rest; there is no remote-worker identity; no network-egress
enforcement; no MCP tool dispatch. Do not store secrets or highly sensitive personal data
until the corresponding phases are complete.
