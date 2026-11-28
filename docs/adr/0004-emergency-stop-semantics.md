# ADR 0004: Emergency stop semantics

- Status: Accepted
- Date: 2026-11-28

## Context
Blueprint section 5.5 requires a stop that cancels active work and blocks new
execution. "Stop" has to be defined precisely for each surface or it will be
inconsistently enforced.

## Decision
While the stop is active (marker file `JARVIS_EMERGENCY_STOP_PATH` or env
`JARVIS_EMERGENCY_STOP`; it survives restarts):

| Surface | Behaviour |
|---|---|
| Observe-tier (T0) tools | Still allowed; they are read-only and needed for diagnosis |
| T1-T4 tools | Denied with `tool.emergency_stop_denied` before any approval is consumed |
| Supervisor graph | Same registry, same denial; status `blocked` |
| `POST /v1/worker/claim` | Returns no task; no new lease is granted |
| Task intake (`POST /v1/tasks`) | Allowed: a task is an inert record |
| Task cancel | Allowed |
| Release (`DELETE /v1/emergency-stop`) | Admin only; audited with the admin principal |

Approvals are never burned by a stopped invocation, so the operator can release the
stop and the same exact approval still works until it expires.

## Consequences
Queued work resumes only after an explicit admin release. Workers that already hold a
lease are told to stop through lease expiry in Phase 2 and through signed stop
messages in Phase 8.
