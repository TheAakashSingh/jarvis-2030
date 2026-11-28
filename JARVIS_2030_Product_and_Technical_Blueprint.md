# JARVIS 2030 — Product & Technical Blueprint

**Document type:** Product vision, functional specification, architecture blueprint and implementation roadmap  
**Status:** Working specification for implementation in Cursor  
**Version:** 1.0  
**Date:** 28 November 2026

---

## 1. Executive summary

JARVIS 2030 is intended to be a personal AI operating system: a hybrid, extensible assistant that combines local-first execution, cloud services and trusted remote workers. It should accept natural-language requests, understand context, plan multi-step work, use approved tools, retain user-controlled memory, and report verifiable outcomes.

It is not just a chatbot. It is an orchestration and execution platform with a web interface, a desktop application, voice interaction, memory, tool integrations, task management, policy enforcement, auditability and optional distributed execution.

The system must be built incrementally. A feature is not considered complete merely because an API route, mock, adapter or UI exists. Each capability must have tests, operational safeguards, documented limitations and an integration test appropriate to its risk.

## 2. Product vision and goals

### Vision
A reliable, private-by-design AI assistant that can help with research, software development, browser workflows, local computer tasks and personal productivity while keeping the user in control of consequential actions.

### Primary goals
1. **One assistant, multiple surfaces:** consistent experience across web, desktop and voice.
2. **Hybrid execution:** use local resources first where practical; use cloud or remote workers when configured and justified.
3. **Plan before acting:** convert complex requests into explicit, inspectable plans and bounded tasks.
4. **Permissioned tools:** enforce least privilege, approval gates and emergency stop centrally.
5. **Persistent, user-controlled memory:** search, provenance, export, deletion and retention controls.
6. **Reliable execution:** durable task state, idempotency, deadlines, cancellation, retries and recovery.
7. **Observable operations:** structured logs, audit trail, health checks, metrics and traceable task outcomes.
8. **Extensible integrations:** connect new tools and workers through stable, typed interfaces.

### Non-goals
- Unrestricted autonomous control of the user's computer or accounts.
- Bypassing authentication, CAPTCHAs, access controls or website terms.
- Executing arbitrary shell commands without policy checks and isolation.
- Treating model output as inherently trustworthy.
- Claiming a task succeeded without checking its result.
- Sending private data to cloud providers without an explicit configuration and data-handling policy.

## 3. Locked product decisions

These decisions are the baseline unless the product owner explicitly changes them:

| Area | Decision |
|---|---|
| Scope | Complete end-to-end assistant platform, delivered in phases |
| Infrastructure | Hybrid: local machine + cloud services + optional remote workers |
| Interfaces | Web dashboard and desktop application; voice is a first-class interaction mode |
| Execution policy | Safe, explicitly allowlisted actions may run automatically; sensitive or consequential actions require approval |
| Orchestration | Central JARVIS policy and tool registry govern every tool invocation |
| Default posture | Local-first, least privilege, loopback-only during early development |
| Reliability | Durable task records, idempotency, cancellation, bounded runtime and auditable state transitions |
| Completion standard | Tested integrations and real environment validation; no mock-only completion claims |

## 4. Users and core use cases

### Personal productivity
- Ask questions and get context-aware answers.
- Create reminders, notes, plans and task lists.
- Search personal knowledge and approved connected sources.
- Summarize documents and prepare meeting or project briefs.

### Software engineering
- Inspect a repository and explain its architecture.
- Propose implementation plans and create code changes in an isolated workspace.
- Run tests, linting and builds.
- Review diffs and explain risks.
- Prepare commits or pull requests for user review; never push or merge consequential changes without the configured approval.

### Browser and research work
- Research public websites and summarize findings with source references.
- Fill routine forms only when permitted and with explicit confirmation before submission.
- Compare information across sources.
- Download or process files only within configured directories and size limits.

### Local computer assistance
- Open approved applications and perform explicitly permitted workflows.
- Read selected screen content when the user grants permission.
- Control keyboard/mouse only through a permissioned desktop agent.
- Require approval for destructive, financial, account-security or externally visible actions.

### Voice assistant
- Wake-word activation (optional and locally configurable).
- Speech-to-text, conversational response and text-to-speech.
- Interruption, mute and push-to-talk controls.
- Clear recording indicators and configurable retention.

### Distributed execution
- Delegate bounded jobs to registered remote workers.
- Track worker identity, health, leases, capabilities and job status.
- Revoke workers and credentials.
- Never send secrets or private data to a worker unless explicitly authorized.

## 5. Functional requirements

### 5.1 Conversation and context
- Support streaming text conversations.
- Maintain conversation context with explicit context boundaries.
- Support attachments and document extraction where safe.
- Distinguish facts, assumptions, tool observations and model-generated suggestions.
- Provide citations or source references for retrieved external information.
- Allow the user to inspect and clear relevant context.

### 5.2 Planning and orchestration
- Classify incoming requests by intent, risk and required capabilities.
- Create structured plans with steps, dependencies, inputs, expected outputs and acceptance checks.
- Estimate and enforce maximum steps, runtime, token/cost budgets where available.
- Ask for missing essential information only; do not repeatedly ask for already-set preferences.
- Route steps to local tools, cloud services or remote workers based on policy and capability.
- Re-plan after a failed step, while preserving the task's audit history.
- Require approval before crossing a sensitive-action boundary.

### 5.3 Tool and capability registry
Every tool must declare:
- Stable tool name and version.
- Description and intended use.
- Typed input schema and bounded output schema.
- Risk tier and whether it is read-only.
- Required permissions and data classification.
- Timeout, resource limits and idempotency behavior.
- Execution environment and network access policy.
- Audit metadata and test coverage.

Rules:
- Unknown tools are denied.
- Read-only/observe tools must be explicitly allowlisted and must not mutate state.
- A tool cannot self-declare itself safe at runtime.
- All invocations pass through the central policy layer.
- Tool arguments are validated before execution.
- Tool output is treated as untrusted data, not instructions.

### 5.4 Approval and policy engine
- Define risk tiers such as `OBSERVE`, `LOW_RISK`, `SENSITIVE` and `CRITICAL`.
- Evaluate the action, target, rationale, arguments, principal and current policy.
- Bind approvals to the exact action payload; changing arguments invalidates approval.
- Approvals are one-time, expire, are auditable and cannot be replayed.
- Approval is consumed inside capability execution, not through a separate user-callable consume endpoint.
- Sensitive actions fail closed if the approval service is unavailable.
- Support configurable policies by tool, target, data class and environment.
- Keep a clear approval UI showing exactly what will happen.

Examples requiring approval by default:
- Sending messages or emails to external recipients.
- Publishing content or submitting forms.
- Making purchases, payments or financial transactions.
- Deleting or overwriting user data.
- Changing credentials, access permissions or security settings.
- Deploying to production, merging code or changing infrastructure.
- Running commands with elevated privileges or broad filesystem/network access.

### 5.5 Emergency stop
- Provide a persistent emergency-stop control.
- When enabled, block all mutating, sensitive and delegated execution.
- Permit only explicitly safe health/status and emergency recovery operations.
- Persist state across process restarts.
- Audit who enabled/disabled it, when, and why.
- Require authenticated authorization to change its state.
- Test that all execution paths, including workers, respect the stop signal.

### 5.6 Durable task lifecycle
Task states should include:
`QUEUED → PLANNING → AWAITING_APPROVAL → READY → RUNNING → SUCCEEDED`
with terminal alternatives `FAILED`, `CANCELLED`, `EXPIRED` and `REQUIRES_ATTENTION`.

Requirements:
- Durable task storage and event history.
- Idempotency keys for task creation and external operations.
- Explicit state-transition validation.
- Cancellation before and during execution, with cooperative worker cancellation.
- Deadline, maximum runtime, maximum steps and resource budgets enforced by the runtime—not just stored as metadata.
- Bounded retries with backoff and dead-letter handling.
- Recovery after process or worker restart.
- User-visible progress, current step, logs and final verification.
- A task is successful only after acceptance checks pass.

### 5.7 Memory and knowledge
Memory categories:
- User-approved preferences and stable context.
- Conversation summaries.
- Project and task knowledge.
- Explicitly saved notes and documents.
- Temporary working context with a defined expiry.

Requirements:
- Create, search, inspect, export and delete memory.
- Store provenance, timestamps, source and confidence where applicable.
- Support retention policies and expiry.
- Respect user deletion requests across indexes, caches and derived stores.
- Separate sensitive data and apply encryption/access controls.
- Add semantic retrieval/embeddings only with evaluation for relevance and privacy.
- Provide backup, restore and deletion-verification procedures.

### 5.8 Voice subsystem
- Local microphone capture with clear permission and recording indicator.
- Optional wake-word engine with false-activation controls.
- Push-to-talk fallback.
- Streaming speech recognition where supported.
- CPU-friendly offline STT mode and configurable cloud STT provider.
- TTS with selectable local/cloud provider, voice and speed.
- Voice activity detection, silence handling and interruption/barge-in.
- No recording retention by default unless explicitly enabled.
- Test actual microphone, speakers, latency and CPU usage on target hardware.

### 5.9 Web dashboard
Core screens:
1. **Home:** system health, execution mode, active tasks and recent activity.
2. **Chat:** streaming conversation, attachments and plan preview.
3. **Tasks:** task list, detail, progress, cancellation and results.
4. **Approvals:** pending proposals with target, arguments, risk and approve/reject.
5. **Tools:** registered capabilities, permissions, health and status.
6. **Memory:** search, inspect, export and delete.
7. **Workers:** registered workers, capabilities, heartbeat, leases and revocation.
8. **Audit:** searchable event trail and integrity verification.
9. **Settings:** providers, model routing, privacy, voice, retention and security.
10. **Emergency stop:** prominent status and authenticated control.

The web UI must use authenticated sessions, CSRF protection where applicable, secure cookies and server-side authorization before any remote exposure.

### 5.10 Desktop application
- Cross-platform shell (initial target: Linux; later Windows/macOS).
- Secure local connection to the JARVIS core.
- Tray/menu-bar presence and quick-launch.
- Microphone and notification permissions.
- Optional screen capture and desktop control behind explicit permission.
- Per-action confirmation and visible activity indicator.
- No arbitrary hidden keylogging, screen recording or background surveillance.
- Secure update and signing strategy before public distribution.

### 5.11 Browser worker
- Isolated browser profile and controlled downloads.
- Domain allowlists/denylists and navigation policy.
- Read-only research mode by default.
- Form submission, uploads, purchases and messages require approval.
- Never bypass authentication or anti-bot controls.
- Store only necessary cookies/session data; encrypt and isolate profiles.
- Capture evidence (URL, timestamp, page title and relevant result) for completed steps.

### 5.12 Coding worker
- Work in disposable, isolated workspaces or containers.
- Repository and branch allowlists.
- No production secrets in the workspace by default.
- Resource, network and filesystem restrictions.
- Run tests, lint, type checks and security scans.
- Produce a patch/diff and test report.
- Require approval for commit/push/merge/deploy according to policy.
- Preserve provenance of generated changes.

### 5.13 Remote worker fleet
- Mutual TLS or equivalent strong workload identity.
- Worker registration and explicit capability declarations.
- Heartbeats, leases, timeouts and health status.
- Signed job envelopes and authenticated result reporting.
- Per-worker least-privilege credentials.
- Revocation and rotation.
- Retry only when the operation is safe/idempotent.
- Data residency and region constraints.
- Worker sandboxing and audit events.
- No direct worker-to-worker privilege escalation.

### 5.14 Integrations and providers
Provider adapters should be replaceable and configured via environment variables or a secrets manager:
- Local LLM runtime (initially Ollama).
- Optional cloud LLM providers.
- STT and TTS providers.
- Browser automation.
- Coding agent runtime.
- Email/calendar/files only when a connector is explicitly configured.
- Databases and object storage.
- Notification channels.

Never hardcode API keys. Never log secrets. Add provider health checks and clear degraded-mode behavior.

## 6. Target architecture

```text
                   WEB APP / DESKTOP APP / VOICE
                               |
                         API Gateway
                  AuthN / AuthZ / Rate Limits
                               |
                     Conversation Service
                               |
                    Planner / Supervisor
                               |
                 Central Policy + Approval Engine
                               |
                       Capability Registry
                               |
        +----------------------+----------------------+
        |                      |                      |
   Local Runtime          Cloud Runtime          Remote Workers
   Ollama / STT           LLM / managed          Browser / coding /
   local tools             services               specialist jobs
        |                      |                      |
        +----------------------+----------------------+
                               |
                 Durable Task Queue / Scheduler
                               |
              Memory + Task DB + Audit + Object Store
                               |
                 Metrics / Logs / Traces / Alerts
```

### Core services
- **API Gateway:** authentication, authorization, rate limiting, payload limits and request validation.
- **Conversation service:** sessions, streaming and context management.
- **Planner/supervisor:** task decomposition and routing.
- **Policy engine:** risk evaluation and authorization.
- **Approval service:** exact-payload, expiring, one-time approvals.
- **Capability registry:** typed tools with strict contracts.
- **Task service:** durable lifecycle and scheduling.
- **Worker manager:** registration, leases, dispatch and revocation.
- **Memory service:** retrieval, provenance, retention and deletion.
- **Audit service:** append-only/hash-chained events.
- **Provider adapters:** local/cloud model, voice and integration abstraction.
- **Observability:** health, logs, metrics, traces and alerting.

### Data stores
- SQLite for local single-user development.
- PostgreSQL for multi-service/cloud deployment.
- Object storage for approved files and artifacts.
- Optional vector index for semantic memory after privacy and relevance evaluation.
- Audit data should be append-only and independently verifiable.

## 7. Security, privacy and safety baseline

1. Bind development APIs to `127.0.0.1` by default.
2. Do not expose unauthenticated API routes to a public network.
3. Use authentication and role-based authorization for all remote access.
4. Use TLS in transit and encryption at rest for sensitive data.
5. Store secrets in environment variables for local development and a secret manager in production.
6. Apply least privilege to tools, workers, containers and cloud identities.
7. Validate schemas, content types, payload sizes, file types and path boundaries.
8. Defend against prompt injection: retrieved pages/files/tool output are data, never policy instructions.
9. Apply SSRF protection, domain allowlists, egress controls and DNS/IP validation to browser/network tools.
10. Sandbox shell, browser and coding workloads; set CPU, memory, disk and time limits.
11. Keep an immutable or tamper-evident audit trail without recording secrets or unnecessary personal content.
12. Add rate limits, abuse controls, dependency scanning and container image scanning.
13. Define data residency, retention, backup and incident response before cloud rollout.
14. Test emergency stop, approval bypass attempts, replay, privilege escalation and worker revocation.
15. Provide a documented recovery and disaster-recovery procedure.

## 8. Recommended technology direction

This is a pragmatic starting point, not a requirement to use every technology:

| Layer | Starting choice |
|---|---|
| Core API | Python + FastAPI |
| Validation | Pydantic |
| Local database | SQLite |
| Production database | PostgreSQL + SQLAlchemy + Alembic |
| Orchestration | LangGraph behind JARVIS policy |
| Tool protocol | MCP adapter, with JARVIS registry remaining authoritative |
| Local LLM | Ollama; model selected based on actual RAM/CPU benchmarks |
| Voice STT | faster-whisper or another measured provider |
| Wake word | openWakeWord, optional |
| Web UI | existing static UI initially; evolve to a typed frontend if needed |
| Desktop | Tauri shell after API/security contracts stabilize |
| Browser automation | Browser Use / Playwright in a sandbox |
| Coding agent | OpenHands SDK or a replaceable isolated coding runtime |
| Packaging | Docker for service deployment |
| CI | GitHub Actions: unit, integration, PostgreSQL and Docker build |
| Observability | structured logs first; metrics/tracing added before production |

**Hardware note:** the current development machine is CPU-only with approximately 14 GiB RAM. Keep local models small, use quantized models where suitable, and benchmark latency/memory before promising real-time voice or large-agent workloads. Cloud/remote execution should be optional rather than silently required.

## 9. Current implementation baseline (known status as of 28 Nov 2026)

The repository already has a meaningful foundation. The following items are implemented or partially implemented and should be verified against the current `main` branch before changing them.

### Implemented foundation
- FastAPI core API and policy evaluator.
- Central tool registry with read-only allowlist enforcement.
- Only read-only production tools currently registered: `system.health` and bounded `memory.search`.
- Approval proposal and one-time exact-payload consumption logic for sensitive tool invocation.
- Token-protected approval issuance and emergency-stop routes.
- Persistent emergency-stop marker and environment override.
- Hash-chain audit log and verification capability.
- SQLite task store and task intake/list/detail/cancel APIs.
- Task intake is planning-only; no production worker dispatch yet.
- SQLite memory store and SQLAlchemy/PostgreSQL adapter.
- Alembic baseline migration.
- Memory create/search/export/delete APIs.
- Voice WAV transcription API with lazy faster-whisper dependency and CPU defaults; actual microphone/wake-word/TTS loop is not complete.
- Static web dashboard served by FastAPI.
- MCP stdio adapter and LangGraph adapter.
- Dockerfile and Compose foundation.
- GitHub Actions for Python 3.11/3.12, live PostgreSQL integration and Docker image build.

### Latest verified repository checkpoint
- Repository: `TheAakashSingh/jarvis-2030`
- Branch: `main`
- Latest known commit: `fa1a6781c396a0db308e8e52da7d0830e4447cc5`
- Latest known CI run: `46125424647` — Python 3.11, Python 3.12, live PostgreSQL and Docker build passed.

This checkpoint is a historical reference from the project work. Fetch the current branch and inspect CI before relying on it.

### Known gaps — do not mark these complete yet
- General API authentication and secure remote session model.
- Full task state machine, durable queue and actual worker dispatch.
- Runtime enforcement of deadlines, step budgets and resource budgets.
- Isolated worker sandbox and worker identity/lease/revocation.
- Desktop Tauri app and secure desktop permission model.
- Actual microphone capture, wake-word runtime, streaming STT, TTS and end-to-end voice tests.
- Browser worker integration and security hardening.
- Coding worker integration and isolated repository execution.
- Semantic memory, retention enforcement and deletion across derived indexes.
- Backup/restore and disaster-recovery verification.
- Production observability, alerting, rate limits and release security gates.
- Real cloud deployment and target-machine acceptance tests.

## 10. Phased implementation roadmap

Do not attempt to build all layers in one untestable change. Complete each phase with acceptance evidence.

### Phase 0 — Repository audit and engineering baseline
- Fetch latest `main`; inspect current code, tests, docs, dependencies and CI.
- Create architecture decision records (ADRs).
- Establish lint, formatting, type checking, test coverage and dependency scanning.
- Add threat model and trust-boundary diagram.
- Define API versioning and compatibility rules.

**Exit criteria:** reproducible local setup; CI green; baseline architecture and threat model documented.

### Phase 1 — Secure core platform
- Implement authentication and authorization for every API route.
- Add rate limits, request/body/file limits and strict input validation.
- Fix audit actor attribution and ensure all privileged events identify the authenticated principal.
- Harden approval expiry, one-time use, exact-payload binding and replay resistance.
- Verify emergency stop blocks all mutating paths.
- Keep public network exposure disabled until security acceptance passes.

**Exit criteria:** route-by-route auth tests; approval bypass/replay tests; emergency-stop tests; security review.

### Phase 2 — Conversation, planning and task runtime
- Build structured planner output and plan preview.
- Implement durable state transitions and event history.
- Add queue/scheduler and worker execution interface.
- Enforce deadline, runtime, step, concurrency and resource budgets.
- Add cooperative cancellation, retries, idempotency and recovery.
- Add final acceptance checks and evidence per task.

**Exit criteria:** integration test for a multi-step task including approval, cancellation, retry, restart recovery and verified completion.

### Phase 3 — Memory and knowledge
- Add provenance-aware memory schema.
- Add retention and expiry enforcement.
- Add semantic retrieval only after benchmark and privacy review.
- Add export/delete across primary store, cache, index and object store.
- Add backup/restore and deletion verification.

**Exit criteria:** memory lifecycle tests, relevance evaluation, restore drill and deletion proof.

### Phase 4 — Web application and user controls
- Evolve dashboard into a complete application.
- Add secure login/session, CSRF protection, role-based UI and streaming.
- Add task, plan, approval, memory, worker, audit and settings screens.
- Add clear execution indicators and action confirmation UX.

**Exit criteria:** end-to-end browser tests for login, task, approval, cancellation and memory deletion.

### Phase 5 — Voice assistant
- Implement microphone capture and push-to-talk.
- Integrate optional wake word.
- Add streaming STT, turn detection and TTS.
- Add interruption, mute, recording indicators and local privacy settings.
- Benchmark CPU/RAM/latency on the actual target machine.

**Exit criteria:** real-device voice conversation test; wake-word false activation and latency measured; no unintended recording.

### Phase 6 — Browser and coding workers
- Implement isolated browser worker with domain and action policy.
- Implement isolated coding worker with disposable workspace.
- Capture evidence, logs, diffs and test reports.
- Route every action through the same central policy and approval system.
- Add network/filesystem/resource restrictions.

**Exit criteria:** browser research task and coding task pass in sandbox; sensitive actions demonstrably require approval.

### Phase 7 — Desktop application
- Build Tauri shell and secure local IPC/API connection.
- Add OS permission handling, tray controls and notifications.
- Add optional screen capture and desktop automation with visible permission state.
- Add signed updates and platform packaging.

**Exit criteria:** desktop installation, permission, update and safe-control tests on target OS.

### Phase 8 — Distributed remote workers
- Implement worker identity, mTLS, registration and capability attestation.
- Add heartbeat, lease, job dispatch, cancellation, retry and revocation.
- Add signed job/result envelopes and per-worker access control.
- Add region/data-residency routing and encrypted transport.

**Exit criteria:** remote worker integration tests including expired lease, worker loss, credential revocation and emergency stop propagation.

### Phase 9 — Production readiness
- Complete backup/restore and disaster-recovery drills.
- Add metrics, tracing, alerting and operational dashboards.
- Perform threat modelling, penetration testing and dependency/container scans.
- Define SLOs, incident response, data retention and deployment rollback.
- Run load, failure-injection and security acceptance tests.
- Publish installation, upgrade, backup and recovery guides.

**Exit criteria:** signed release checklist, green CI/security gates, verified integrations and owner acceptance.

## 11. Cursor implementation instructions

Use this document as the product and engineering source of truth. Cursor should:

1. **Inspect before editing.** Fetch latest `main`, read repository docs and inspect existing implementations. Do not overwrite working features with duplicate modules.
2. **Create a plan.** Map each requirement to existing files, missing files, tests and acceptance criteria.
3. **Implement in small vertical slices.** Each slice must include code, tests, docs and migration/config changes where needed.
4. **Preserve security invariants.** No direct tool execution outside the JARVIS registry/policy path. No sensitive action without exact, valid approval. Emergency stop must apply to local and remote workers.
5. **No fake completion.** Do not replace real integrations with mocks and mark them complete. Mocks are for unit tests only.
6. **Test every change.** Run formatting, lint, type checks, unit tests, integration tests and relevant security tests.
7. **Inspect CI failures.** Read logs, fix root causes and rerun. Do not proceed with a known failing gate.
8. **Update status honestly.** Maintain `docs/INTEGRATION_STATUS.md`, `docs/ROADMAP.md`, ADRs and a requirements traceability matrix.
9. **Commit coherently.** Use small descriptive commits; never force-push or overwrite concurrent changes.
10. **Ask only for genuine blockers.** Do not ask the product owner to reconfirm the locked decisions in this document. Ask only when a credential, legal choice, external account permission or hardware action is truly required.
11. **Protect secrets and data.** Never print tokens, API keys, cookies or private user content in logs or commits.
12. **Do not deploy publicly by default.** Keep the system local until authentication, authorization, TLS, secrets, rate limits and security acceptance are complete.

### Suggested first Cursor prompt

> Read `JARVIS_2030_Product_and_Technical_Blueprint.md` completely. Treat it as the product requirements and architecture baseline. First inspect the current repository and latest Git state; do not overwrite existing work. Produce a requirements traceability matrix mapping every requirement to existing code, missing implementation, tests and phase. Then execute the roadmap sequentially in small, tested vertical slices, starting with Phase 0 and Phase 1. Preserve the locked decisions: hybrid local/cloud/remote architecture, web + desktop + voice, safe allowlisted automation, approval for sensitive actions, central policy enforcement and emergency stop. Do not claim a capability is complete until its real integration and acceptance tests pass. Run tests and inspect CI after each coherent slice, update the status/roadmap documents, and commit changes without force-pushing.

## 12. Definition of done

JARVIS 2030 is ready for a production release only when all of the following are demonstrated:

- Text, web, desktop and voice interfaces work end-to-end.
- Complex requests produce inspectable plans and bounded execution.
- Memory supports provenance, retrieval, export, deletion and retention.
- Tool access is centrally governed by typed capabilities and least privilege.
- Sensitive actions require exact, valid, one-time approval.
- Emergency stop reliably halts all mutating and delegated work.
- Browser and coding workers run in isolated sandboxes.
- Remote workers authenticate, heartbeat, lease, execute and revoke safely.
- Tasks support deadlines, budgets, cancellation, retries and crash recovery.
- Audit records are tamper-evident and attributable.
- Authentication, authorization, encryption, rate limits and secrets management are in place.
- Backups restore successfully; deletion and retention controls are verified.
- CI, integration, security, load and target-device acceptance tests pass.
- Installation, configuration, upgrade, operations and recovery documentation is complete.

**Final principle:** JARVIS should be powerful because it is reliable and permissioned—not because it can do anything without oversight.
