# ADR 0005: Task runtime and conversation trust boundaries

Status: accepted

## Context

Phase 2 turns task intake into an executing system. Two risks dominate: a runtime that can
act without durable state or approval, and a model whose context mixes trusted instructions
with untrusted tool, web and file content.

## Decisions

### Task runtime

- Task status changes only through the transition table in `taskstate.py`; an invalid
  transition raises instead of being silently applied. Every change appends a row to the
  event history (`task_events`), which is what the SSE stream and `GET /v1/tasks/{id}/events`
  serve.
- A worker owns a task through a **lease**. Heartbeats extend it; an expired lease lets
  another worker reclaim the task. A task that keeps losing its worker moves to
  `REQUIRES_ATTENTION` (dead letter) instead of looping.
- Plans are typed (`Plan`/`PlanStep`) and always treated as untrusted input, including
  output from the Ollama planner: unknown tools, missing acceptance checks, over-budget
  plans and empty plans are rejected before anything is persisted. A failed model plan
  falls back to the rule-based planner.
- Steps that need approval stop at `AWAITING_APPROVAL`. Only the admin credential can
  approve; approval issues a one-time approval for the *exact stored action digest*, and
  the registry consumes it during execution.
- Retries (capped exponential backoff) apply only to read-only steps. After a crash a
  read-only step is re-run, while a side-effecting step goes to `REQUIRES_ATTENTION`
  because we cannot know whether it completed.
- A task only reaches `SUCCEEDED` after its acceptance checks are re-verified against the
  recorded evidence.
- Emergency stop pauses running tasks (leases are released back to `READY`), blocks new
  claims and heartbeats, and is lifted by the admin.
- The embedded worker is opt-in (`JARVIS_LOCAL_WORKER_ENABLED`); it can only run tools
  registered in `ToolRegistry`.

### Conversations

- Messages carry a `kind`: `user`, `fact`, `assumption`, `tool_observation`,
  `model_suggestion`. Only `user` turns enter the instruction channel. Everything else is
  fenced in `<<DATA ...>> ... <<END DATA>>` blocks and the system prompt tells the model
  not to obey instructions inside them. Stored text has `<<`/`>>` neutralised so it cannot
  forge a fence or a fake user turn.
- The context actually sent is inspectable (`GET .../context`) and clearable
  (`DELETE .../messages`); the budget drops the oldest messages first and reports which.
- Conversations are owned by the authenticated principal; other principals get 404.
- Streaming uses SSE (`start`, `token`, `done` | `error`). Provider errors become generic
  `error` events and never store a partial assistant reply.

## Consequences

- Prompt-injection resistance is defence in depth, not a guarantee: the hard control is that
  tools are policy-gated and approvals are exact, regardless of what the model says.
- The queue is SQLite-only today; a PostgreSQL queue is tracked in `TRACEABILITY.md`.
