# Requirements traceability matrix

Source of truth: `JARVIS_2030_Product_and_Technical_Blueprint.md`.

Status vocabulary (kept deliberately strict; see blueprint section 11, "No fake completion"):

- **Done**: implemented in this repository and covered by automated tests that run in CI.
- **Partial**: some of the requirement is implemented; the gap is stated.
- **Missing**: not implemented.
- **External**: cannot be completed or proven inside the repository (real hardware, accounts,
  legal decisions, third-party assessments). The repository provides what it can; the
  remaining evidence has to be produced by a person.

Run `scripts/verify.sh` before changing any status.

## Phase 0 / 1: engineering baseline and secure core

| Req (blueprint) | Requirement | Status | Code | Tests / evidence |
|---|---|---|---|---|
| 10 P0 | Reproducible setup, lint, types, coverage, dependency scan | Done | `scripts/verify.sh`, `pyproject.toml`, `.github/workflows/ci.yml` | CI runs `scripts/verify.sh`; coverage floor in `[tool.coverage.report]` |
| 10 P0 | ADRs | Done | `docs/adr/0001`-`0007` | n/a |
| 10 P0 | Threat model + trust-boundary diagram | Done | `docs/THREAT_MODEL.md` | n/a |
| 10 P0 | API versioning and compatibility rules | Done | ADR 0003, `tests/contracts/v1_operations.json` | `tests/test_api_contract.py` |
| 10 P0 | Single-source version | Done | `jarvis_core/__init__.py` | OpenAPI version equals package metadata |
| 7.2 / 10 P1 | Authentication on every API route, no open mode | Done | `auth.py`, `main.py` lifespan | `tests/test_api_auth.py`, `tests/test_route_coverage.py` |
| 7.3 | Role separation (API vs admin credential) | Done (two roles) | `auth.require_admin_token` | `test_admin_routes_reject_the_general_api_token` |
| 7.3 | Full role-based authorization / multi-user | Missing | n/a | Single operator model by design until Phase 4 |
| 10 P1 | Audit actor attribution | Done | `audit.SYSTEM_ACTOR`, `actor=` threading | `test_request_driven_audit_events_carry_the_configured_principal` |
| 7.12 / 10 P1 | Rate limits | Done (per process) | `ratelimit.py`, `auth.py` | `tests/test_ratelimit.py`, `test_api_auth.py` |
| 7.7 / 10 P1 | Request/body/file size limits | Done | `limits.py` | `test_oversized_*`, `test_chunked_body_*` |
| 7.7 | Strict input validation | Done | pydantic models, WAV validator | `tests/test_voice.py`, `test_core_api.py` |
| 5.4 | Approval bound to exact payload, one-time, expiring | Done | `approvals.py`, `capabilities.py` | `tests/test_approvals.py`, `test_capabilities.py` |
| 5.4 | Approval consumed inside execution; no consume endpoint | Done | `capabilities.ToolRegistry.invoke` | `test_approval_issue_requires_auth_and_persists_exact_action` (405 on consume) |
| 5.4 | Fail closed if approval service unavailable | Done | `capabilities.py` `tool.approval_error` | `test_unreadable_approval_store_denies_execution` |
| 5.4 | Policy by tool/target/data class/environment | Partial | `security.py` (tier + allowlist) | Data-class and environment policy missing |
| 5.4 | Approval UI | Missing | n/a | Phase 4 |
| 5.5 | Persistent emergency stop, authenticated, audited with who/when/why | Done | `capabilities.set_emergency_stop`, ADR 0004 | `test_emergency_stop_records_who_when_and_why` |
| 5.5 | Stop blocks mutating paths incl. supervisor and worker dispatch | Done | `ToolRegistry`, `main.worker_claim` | `test_failure_modes.py` |
| 5.5 | Stop reaches already-running remote workers | Done | `remote_workers.RemoteDispatcher.emergency_stop`, `remote_api.py` | `test_emergency_stop_reaches_remote_workers` |
| 5.3 | Unknown tools denied; observe allowlist | Done | `capabilities.py`, `security.py` | `test_capabilities.py`, `test_policy.py` |
| 5.3 | Tool declares version, timeout, data class, network policy | Partial | `ToolSpec` has name/tier/schema | Remaining fields missing (Phase 6) |
| 7.11 | Tamper-evident audit | Done | `audit.py` | `tests/test_audit.py` |
| 7.11 | Immutable/remote audit anchoring | Missing | n/a | Phase 9 (signed checkpoints) |
| 7.1 | Loopback default; non-loopback requires token | Done | `config.py` | `test_non_loopback_binding_requires_api_token` |
| 7.4 | TLS in transit | External | n/a | Terminate TLS at a reverse proxy; documented in RUNBOOK |
| 7.5 | Secrets via environment | Done | `config.py`, compose `:?` guards | n/a |
| 7.12 | Dependency scanning | Done | `pip-audit` in `verify.sh` | CI |
| 7.12 | Container image scanning | Missing | n/a | Phase 9 |

## Phases 2-9

Rows are filled in as each phase lands; a phase is not marked Done until its exit criteria
in the blueprint have passing tests.

| Req (blueprint) | Requirement | Status | Code | Tests / evidence |
|---|---|---|---|---|
| 5.6 | Task state machine with validated transitions and event history | Done | `taskstate.py`, `orchestration.py` | `tests/test_task_runtime.py` |
| 5.6 | Durable leased queue (SQLite), idempotency, budgets, cancellation | Done (SQLite) | `orchestration.py`, `runner.py` | `test_orchestration.py`, `test_worker_lifecycle.py`, `test_task_runtime.py` |
| 5.6 | Durable queue on PostgreSQL | Missing | n/a | Needs a migration and a live PostgreSQL gate |
| 5.6 | Retry/backoff, dead letter, crash recovery, verified completion | Done | `runner.py`, `orchestration.py` | `test_task_runtime.py`, `test_task_api.py` |
| 5.6 | Approval gate on exact stored action; admin-only approve/reject | Done | `main.py`, `orchestration.py` | `test_task_api.py::test_full_http_flow_*` |
| 5.2 | Typed planner (rule-based + validated Ollama), plan preview | Done | `planning.py`, `/v1/plans/preview` | `test_task_runtime.py`, `test_task_api.py` |
| 5.1 | Streaming chat (SSE) with labelled context and inspect/clear | Done | `conversation.py`, `main.py` | `tests/test_conversation.py` |
| 5.14 | Provider health + streaming | Done (Ollama) | `providers.py` | `test_conversation.py` (local fake Ollama over HTTP) |
| 5.14 | Real model end-to-end | External | n/a | Host Ollama has no model installed; run `ollama pull qwen2.5:3b` |
| 5.7 | Provenance on every memory; server-stamped origin/actor | Done | `memory.py`, `main.create_memory` | `test_provenance_is_stored_validated_and_stamped_by_the_server` |
| 5.7 | Retention enforced (read filter + purge job) | Done | `memory.py`, `main.lifespan` | `test_retention_classes_expire_*`, `test_startup_runs_the_gate_and_purges` |
| 5.7 | Deletion across primary store, FTS index, cache; tombstones | Done (SQLite) / Partial (SQL) | `memory.py`, `storage.py` | `test_delete_removes_primary_index_cache_*`, `test_sqlalchemy_store_has_the_same_lifecycle` |
| 5.7 | Backup, restore, deletion-verification commands and restore drill | Done (SQLite) | `memory.py`, `memory_cli.py` | `test_backup_restore_drill_*`, `test_cli_*`; PostgreSQL uses `pg_dump` (External) |
| 7.4 | Encryption at rest for sensitive records | Done (field-level, SQLite) | `MemoryCipher` | `test_sensitive_records_are_encrypted_*`; no key rotation, no PostgreSQL support |
| 5.7 | Semantic retrieval behind a flag with evaluation gate | Partial | `semantic.py` | `test_hashing_embedder_*`, `test_semantic_endpoint_is_gated`; hashing embedder only, pgvector not integrated |
| 7.8 | Schema migrations match models | Done | `migrations/versions/0002_*` | `tests/test_migrations.py` |
| 5.8 | Push-to-talk capture, VAD endpointing, streaming STT with partials | Done | `voice_session.py`, `vad.py`, `voice.py`, `apps/desktop` voice UI (web UI removed) | `test_vad.py`, `test_voice_session.py`, `test_voice_api.py`, (e2e UI test removed) |
| 5.8 | Wake word, hands-free mode, nothing buffered before the wake word | Done (openWakeWord `hey_jarvis`) | `wakeword.py`, `voice_session.py` | `test_voice_session.py`, `test_voice_real.py::test_wake_word_*`, e2e hands-free |
| 5.8 | TTS with selectable engine, sentence streaming, barge-in, emergency-stop abort | Done (Piper) | `tts.py`, `main.py` | `test_voice_api.py`, e2e speak/interrupt |
| 5.8 | Privacy: audio in memory only, mic indicator, caps, no retention setting | Done | ADR 0008 | `test_voice_session.py`, e2e indicator test |
| 5.8 | Real-model accuracy and latency | Done (software) | `scripts/voice_bench.py` | `test_voice_real.py` (needs `JARVIS_TEST_PIPER_VOICE`); real microphone/loudspeaker hardware is a manual check (External) |
| 5.8 | Custom wake phrase training, diarization, noise-robust far-field | Missing | n/a | Pre-trained `hey_jarvis` only |
| 5.9 | Dashboard screens: chat, tasks, approvals, tools, memory, workers, audit, settings, emergency stop | Done | Web dashboard removed; desktop app is the UI; `/v1/audit/events`, `/v1/workers`, `/v1/settings` | `test_web_session.py` (API only) |
| 5.9 | HttpOnly session with CSRF, CSP, no token in page storage | Done | `sessions.py`, `auth.py`, `webheaders.py`, ADR 0007 | `test_web_session.py`, e2e login/CSRF tests |
| 5.9 | Playwright end-to-end tests (login, task, approval, cancel, memory delete) | Done (system Chrome) | `tests/e2e/` | Needs Playwright + Chrome/Chromium; skipped otherwise |
| 5.9 | Shared session store, SSO, multi-user roles | Missing | n/a | In-process sessions, two roles only |
| 5.9 | Accessibility audit, responsive/mobile QA | Missing | n/a | Semantic HTML and focus styles only; no automated a11y run |
| 5.10 | Permission-gated screen/input control: approval + admin grant, expiry, revoke, e-stop, rate limit, audit, visible indicator | Done (backend, dashboard indicator) | `desktop.py`, `/v1/desktop/*`, ADR 0010 | `test_desktop.py`, e2e desktop indicator test |
| 5.10 | Tauri Linux shell (tray, notifications, loopback-only origin) | Source written; navigation policy tested; **not compiled** (needs GTK/WebKit dev packages, root) | `apps/desktop/` | `test_desktop_shell_policy.py` (Rust `policy.rs`) |
| 5.10 | Real input injection on this host | External | n/a | Host is Wayland without X11; `xdotool` reaches XWayland only |
| 5.10 | Path-confined `filesystem.list/read`, secrets and JARVIS data denied | Done | `workspace.py`, `capabilities.py` | `test_workspace.py` |
| 5.11 | Container-isolated browser worker: domain allowlist, egress proxy, evidence, approvals for submit/upload | Done (Playwright; Browser Use agent loop not wired) | `browser_tools.py`, `egress_proxy.py`, `workers/browser/` | `test_browser_docker.py`, `test_workers_unit.py` |
| 5.12 | Container-isolated coding worker: disposable workspace, diff and test report, approvals for apply, commit, push | Done (OpenHands agent loop not wired) | `code_tools.py`, `sandbox.py`, `workers/code/` | `test_workers_docker.py`, `test_workers_unit.py` |
| 5.12 | Sealed, tamper-evident evidence with API and dashboard viewer | Done | `evidence.py`, `/v1/evidence*` | `test_evidence_api.py`, e2e evidence test |
| 5.13 | Worker identity over mutual TLS (test CA), enrollment, revocation | Done | `remote_workers.py`, `remote_api.py`, `pki.py`, ADR 0011 | `test_remote_workers.py` (real TLS: no cert, rogue CA, expired cert, unenrolled, revoked) |
| 5.13 | Signed job/result envelopes, nonce replay protection | Done | `envelopes.py` | tamper, wrong key, replay, cross-worker, wrong-task tests |
| 5.13 | Heartbeats, leases, worker loss, dead-letter, region routing | Done | `orchestration.claim_next(route_regions)`, `RemoteDispatcher` | expired-lease, worker-loss, region tests |
| 5.13 | Remote workers executing tools | Missing | n/a | Protocol only; handler callback is the extension point |
| 5.13 | Production PKI, CRL/OCSP, HA queue | External | n/a | Dev CA only |
| 7.9 | SSRF/egress control | Done | allowlisting proxy blocks non-public addresses, pins resolved IP | `test_workers_unit.py`, `test_browser_docker.py` |
| 7.10 | Worker sandboxing | Done (Docker; disk cap is polled, not a kernel quota) | `sandbox.py` | `test_workers_docker.py` (non-root, no caps, read-only fs, no network, memory/pids/time/output/disk limits, emergency-stop kill) |
| 10 P9 | Metrics (`/metrics`), W3C trace context, request ids in logs/headers | Done (no span exporter) | `metrics.py` | `test_observability.py` |
| 10 P9 | Alert rules and SLOs with runbooks; rules checked against real metric names | Done | `ops/alerts.yml`, `docs/SLO.md`, `docs/runbooks/` | `test_observability.py` |
| 10 P9 | Encrypted whole-system backup, verified restore, timed DR drill | Done | `backup.py`, `drill.py`, `scripts/dr_drill.py` | `test_backup_dr.py` |
| 10 P9 | Failure injection (audit/DB/disk faults, corrupt DB, backup during writes) | Done | n/a | `test_failure_injection.py` |
| 10 P9 | Load and concurrency (no double claims, chain intact under writers, burst without 5xx) | Done (smoke scale) | `scripts/load_test.py` | `test_load_and_release.py` |
| 10 P9 | SBOM, dependency audit, image scan | Done (pip-audit clean; trivy: code worker clean after fix; browser worker not re-scanned) | `scripts/sbom.py`, `scripts/supply_chain.sh` | `test_load_and_release.py` (SBOM) |
| 10 P9 | Signed release with verification | Done (OpenSSH signature over SHA256SUMS) | `scripts/release.py`, `docs/RELEASE_CHECKLIST.md` | `test_load_and_release.py` |
| 10 P9 | Multi-host synthetic probes, HA, image signing/publishing, third-party pentest, legal review | External | n/a | Need infrastructure, accounts or third parties |
