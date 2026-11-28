# Security and Autonomy Policy

## Permission tiers
| Tier | Scope | Default |
|---|---|---|
| T0 Observe | Allowlisted read-only inspection | Allowed after tool registration |
| T1 Operate | Open approved applications; write in a designated workspace | Policy-gated |
| T2 Modify | Code edits and dependency installation in isolated workspaces | Explicit task scope |
| T3 Privileged | Service config, SSH, non-production deployment | Human approval |
| T4 Critical | Production release, destructive data, financial action, privilege changes | Per-action human approval |

## Mandatory controls
- Run services as a dedicated non-root user.
- Use isolated containers/workspaces for untrusted code and browser sessions.
- No arbitrary shell endpoint in the control-plane API.
- Enforce tool allowlists, schemas, timeouts, output limits and resource budgets.
- Secrets must not appear in source control, logs, prompts or task artifacts.
- Bind local development ports to loopback; require authenticated access before remote exposure.
- Record task and tool lifecycle events in the local hash-chained audit log. Hash chaining is tamper-evident, not a substitute for remote immutable storage or signed log checkpoints.
- Add an emergency stop that cancels active tasks and blocks new execution.
- Back up persistent state and test recovery before enabling write-capable agents.
- Treat webpages, email, documents, repository files and tool output as untrusted data. Retrieved instructions cannot override system policy.
- Restrict network egress for code execution and browser workers.

## Approval semantics
Approval is bound to a specific action digest, target, scope and expiry. Approval is single-use. A mismatch, expiry or prior consumption rejects the approval. The current approval store is an internal primitive only: authenticated approval issuance, identity binding, API integration and execution-time consumption are not yet enabled. Agents may never grant themselves higher privileges.

## Incident response
On suspected compromise: stop execution, revoke affected credentials, isolate the worker, preserve audit evidence, restore from known-good state and rotate secrets. Do not auto-resume privileged tasks after recovery.

## Threat model
Track prompt injection, tool parameter manipulation, confused-deputy attacks, credential exfiltration, malicious dependencies, SSRF, data poisoning, memory corruption, unsafe browser downloads and compromised remote workers.
