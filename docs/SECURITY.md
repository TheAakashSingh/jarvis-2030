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

## Authentication and attribution
Authentication is mandatory ([ADR 0002](adr/0002-mandatory-authentication-and-principals.md)).
- `JARVIS_API_TOKEN` (>= 32 chars) guards every `/v1` route; only `/health` and `/v1/session/login` are public. The
  service refuses to start without it, and a route-coverage test fails if any operation is
  reachable without credentials.
- `JARVIS_ADMIN_TOKEN` (distinct, >= 32 chars) is additionally required for approvals,
  emergency stop and worker routes. The API token receives 403 there.
- Audit events carry the configured principal (`JARVIS_API_PRINCIPAL` /
  `JARVIS_ADMIN_PRINCIPAL`). `jarvis-core` appears only on core-originated events.
- Failed logins are throttled per client address; authenticated traffic is rate-limited per
  principal; request bodies are size-capped per route. All three emit audit events.
- Limits are per process. A multi-replica deployment needs a shared limiter store.
- Browser access uses HttpOnly SameSite=Strict session cookies with CSRF tokens and a strict
  CSP ([ADR 0007](adr/0007-browser-sessions-and-csrf.md)); the page never stores the token.
- Interactive docs and the OpenAPI schema are served only when `JARVIS_ENV=development`.

## Voice privacy
- Audio is held in memory only, wiped when the utterance finishes, is aborted or the session
  idles out, and is never written to disk or the audit log; transcripts are returned to the
  caller and enter the system only if the user sends them to chat ([ADR 0008](adr/0008-voice-pipeline-and-privacy.md)).
- In wake-word mode nothing is buffered before the wake word fires.
- The dashboard shows a "MIC LIVE" indicator whenever the microphone stream is open and closes
  it the moment the button is released, the toggle is cleared or the session expires.
- Voice sessions are per principal and capped; emergency stop aborts all sessions and playback.

## Sandboxed workers
- Containers run unprivileged with a read-only root, all capabilities dropped, `no-new-privileges`, bounded CPU, memory, PIDs, time, output and disk, and no network. Browser jobs get a job-private internal network whose only exit is an allowlisting proxy that refuses non-public addresses (loopback, private, link-local, metadata) and connects to the address it checked.
- Mounts come only from the sandbox directory; the Docker socket and host paths are never mounted. The emergency stop kills running containers.
- Tool tiers: `code.run`, `browser.read` Operate; `code.apply_diff`, `browser.submit_form` Modify; `git.commit`, `browser.upload` Privileged; `git.push` Critical. All need exact approvals; apply and upload are bound to content digests.
- Page text, logs and diffs are untrusted data; evidence is sealed with hashes and served as inert text. See [ADR 0009](adr/0009-sandboxed-workers.md) for limits (disk cap is polled; git repo config is trusted).

## Desktop control
- Screen and input need an exact approval **and** an active admin grant (scope `screen`/`input`, at most 15 minutes, in memory only). The emergency stop and a restart revoke every grant. A banner shows on every dashboard screen and on the desktop tray while a grant is live. Screenshots are sealed evidence; typed text is never logged. See [ADR 0010](adr/0010-desktop-control.md).

## Remote workers
- A separate mTLS-only listener. Workers are enrolled by certificate fingerprint plus an Ed25519 key, receive core-signed jobs with one-time nonces, and return worker-signed results. Revocation and the emergency stop release leases immediately. They never hold the admin token. See [ADR 0011](adr/0011-remote-workers.md).

## Approval semantics
Approval is bound to the canonical digest of the whole action (tool, tier, target, rationale
and arguments) and has an expiry. Approval is single-use and is consumed atomically
immediately before execution. A mismatch, expiry or prior consumption rejects the action.
Approvals are issued only through the admin-authenticated `POST /v1/approvals` and recorded
with the admin principal. If the approval store cannot be read the action is denied
(`tool.approval_error`); it never fails open. A call blocked by the emergency stop does not
consume the approval. Agents may never grant themselves higher privileges.

## Emergency stop
See [ADR 0004](adr/0004-emergency-stop-semantics.md). While active, every non-observe tool is
denied, workers receive no new leases, and release is admin-only and audited. The stop is
persisted and survives restarts.

## Incident response
On suspected compromise: stop execution, revoke affected credentials, isolate the worker, preserve audit evidence, restore from known-good state and rotate secrets. Do not auto-resume privileged tasks after recovery.

## Threat model
Track prompt injection, tool parameter manipulation, confused-deputy attacks, credential exfiltration, malicious dependencies, SSRF, data poisoning, memory corruption, unsafe browser downloads and compromised remote workers.
