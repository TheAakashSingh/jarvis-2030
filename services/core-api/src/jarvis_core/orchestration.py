import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from jarvis_core.audit import SYSTEM_ACTOR, AuditLog
from jarvis_core.planning import Plan
from jarvis_core.schemas import TaskRecord, TaskStatus
from jarvis_core.taskstate import (
    CANCELLABLE,
    assert_transition,
)

USER_PLANNER = "user"
# `list` is also a method name on TaskOrchestrator, so annotate with aliases.
Rows = list[dict[str, object]]
StepIds = list[str]


class IdempotencyConflict(ValueError):
    """An idempotency key was reused with a different task payload."""


class TaskOrchestrator:
    """Durable single-node task queue with leases and bounded worker lifecycle.

    This is a queue/lease protocol, not an agent executor. A worker must still
    implement the task handler and route every capability through ToolRegistry.
    """

    def __init__(
        self, database_path: str = "./data/tasks.db", audit_log: AuditLog | None = None
    ) -> None:
        self.database_path = database_path
        self.audit_log = audit_log
        Path(database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    constraints_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    note TEXT NOT NULL,
                    idempotency_key TEXT,
                    deadline_at TEXT,
                    max_runtime_seconds INTEGER NOT NULL DEFAULT 300,
                    max_steps INTEGER NOT NULL DEFAULT 20,
                    worker_id TEXT,
                    lease_expires_at TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    steps_completed INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(tasks)")
            }
            migrations = {
                "idempotency_key": "TEXT",
                "deadline_at": "TEXT",
                "max_runtime_seconds": "INTEGER NOT NULL DEFAULT 300",
                "max_steps": "INTEGER NOT NULL DEFAULT 20",
                "worker_id": "TEXT",
                "lease_expires_at": "TEXT",
                "started_at": "TEXT",
                "finished_at": "TEXT",
                "steps_completed": "INTEGER NOT NULL DEFAULT 0",
                "recoveries": "INTEGER NOT NULL DEFAULT 0",
                "max_recoveries": "INTEGER NOT NULL DEFAULT 3",
                "pending_step": "TEXT",
                "plan_json": "TEXT",
                "result_json": "TEXT",
            }
            for name, declaration in migrations.items():
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE tasks ADD COLUMN {name} {declaration}"
                    )
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_idempotency_key
                ON tasks(idempotency_key) WHERE idempotency_key IS NOT NULL
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_dispatch ON tasks(status, created_at)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS task_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT,
                    actor TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, sequence)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS task_steps (
                    task_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    approval_id TEXT,
                    result_json TEXT,
                    evidence_json TEXT,
                    error TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    PRIMARY KEY (task_id, step_id)
                )
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection that commits or rolls back on exit and is always closed."""
        connection = sqlite3.connect(self.database_path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _audit(
        self, event: str, task_id: UUID, details: dict[str, object], actor: str = SYSTEM_ACTOR
    ) -> None:
        if self.audit_log is not None:
            self.audit_log.append(event, actor, str(task_id), details)

    @staticmethod
    def _record_event(
        connection: sqlite3.Connection,
        task_id: str,
        event_type: str,
        actor: str,
        details: dict[str, object] | None = None,
        from_status: str | None = None,
        to_status: str | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO task_events
            (task_id, event_type, from_status, to_status, actor, details_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id, event_type, from_status, to_status, actor,
                json.dumps(details or {}, sort_keys=True, default=str),
                datetime.now(UTC).isoformat(),
            ),
        )

    def _transition(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
        target: TaskStatus,
        actor: str,
        note: str,
        event_type: str,
        details: dict[str, object] | None = None,
        **fields: object,
    ) -> None:
        """Validate and apply a status change, recording it in the event history.

        Must run inside an open (BEGIN IMMEDIATE) transaction so the check and the
        update are atomic with respect to other workers.
        """
        current = TaskStatus(row["status"])
        assert_transition(current, target)
        now = datetime.now(UTC).isoformat()
        assignments = {"status": target.value, "updated_at": now, "note": note, **fields}
        if target in {
            TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED,
            TaskStatus.EXPIRED,
        } and "finished_at" not in assignments:
            assignments["finished_at"] = now
        columns = ", ".join(f"{name}=?" for name in assignments)
        connection.execute(
            f"UPDATE tasks SET {columns} WHERE id=?",
            (*assignments.values(), row["id"]),
        )
        self._record_event(
            connection, row["id"], event_type, actor, details, current.value, target.value
        )

    def events(
        self, task_id: UUID, after_sequence: int = 0, limit: int = 200
    ) -> Rows:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM task_events WHERE task_id=? AND sequence>?
                ORDER BY sequence ASC LIMIT ?
                """,
                (str(task_id), after_sequence, limit),
            ).fetchall()
        return [
            {
                "sequence": row["sequence"],
                "event_type": row["event_type"],
                "from_status": row["from_status"],
                "to_status": row["to_status"],
                "actor": row["actor"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def accept(
        self, task: TaskRecord, actor: str = SYSTEM_ACTOR, plan: Plan | None = None
    ) -> TaskRecord:
        if task.idempotency_key:
            existing = self.get_by_idempotency_key(task.idempotency_key)
            if existing is not None:
                if not self._same_request(existing, task, plan):
                    raise IdempotencyConflict(
                        "Idempotency key already belongs to a different task payload"
                    )
                return existing

        now = datetime.now(UTC)
        task.status = TaskStatus.PLANNING
        task.created_at = now
        task.updated_at = now
        task.note = (
            "Persisted in the durable queue. No agent or external capability has run; "
            "a worker must claim this task."
        )
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO tasks
                    (id, goal, constraints_json, status, created_at, updated_at, note,
                     idempotency_key, deadline_at, max_runtime_seconds, max_steps,
                     steps_completed, max_recoveries, plan_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        str(task.id), task.goal, json.dumps(task.constraints),
                        task.status.value, task.created_at.isoformat(),
                        task.updated_at.isoformat(), task.note, task.idempotency_key,
                        task.deadline_at.isoformat() if task.deadline_at else None,
                        task.max_runtime_seconds, task.max_steps, task.max_recoveries,
                        plan.model_dump_json() if plan else None,
                    ),
                )
                self._record_event(
                    connection, str(task.id), "task.accepted", actor,
                    {"has_plan": plan is not None}, None, task.status.value,
                )
                if plan is not None:
                    for position, plan_step in enumerate(plan.steps):
                        connection.execute(
                            "INSERT INTO task_steps (task_id, step_id, position, status) "
                            "VALUES (?, ?, ?, 'pending')",
                            (str(task.id), plan_step.id, position),
                        )
                    self._record_event(
                        connection, str(task.id), "plan.created", actor,
                        {"planner": plan.planner, "steps": len(plan.steps), "supplied": True},
                    )
        except sqlite3.IntegrityError:
            if task.idempotency_key:
                existing = self.get_by_idempotency_key(task.idempotency_key)
                if existing is not None:
                    if self._same_request(existing, task, plan):
                        return existing
                    raise IdempotencyConflict(
                        "Idempotency key already belongs to a different task payload"
                    ) from None
            raise
        self._audit("task.accepted", task.id, {
            "goal_length": len(task.goal),
            "constraints_count": len(task.constraints),
            "idempotency_key_present": task.idempotency_key is not None,
            "max_runtime_seconds": task.max_runtime_seconds,
            "max_steps": task.max_steps,
        }, actor)
        return task

    def _same_request(
        self, existing: TaskRecord, incoming: TaskRecord, plan: Plan | None = None
    ) -> bool:
        existing_plan = self.get_plan(existing.id)
        if plan is None:
            # Planner-generated plans are stored later; only caller-supplied ones are compared.
            plan_matches = existing_plan is None or existing_plan.planner != USER_PLANNER
        else:
            plan_matches = existing_plan == plan
        return (
            plan_matches
            and existing.max_recoveries == incoming.max_recoveries
            and existing.goal == incoming.goal
            and existing.constraints == incoming.constraints
            and existing.deadline_at == incoming.deadline_at
            and existing.max_runtime_seconds == incoming.max_runtime_seconds
            and existing.max_steps == incoming.max_steps
        )

    def get_by_idempotency_key(self, key: str) -> TaskRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return self._to_record(row) if row else None

    def get(self, task_id: UUID) -> TaskRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = ?", (str(task_id),)
            ).fetchone()
        return self._to_record(row) if row else None

    def count_by_status(self) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS n FROM tasks GROUP BY status").fetchall()
        return {row["status"]: row["n"] for row in rows}

    def oldest_queued_age_seconds(self) -> float:
        """Age of the oldest task that is waiting for a worker (0 when the queue is empty)."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT MIN(created_at) AS oldest FROM tasks WHERE status IN (?, ?)",
                (TaskStatus.PLANNING.value, TaskStatus.READY.value)).fetchone()
        if row is None or row["oldest"] is None:
            return 0.0
        return max(0.0, (datetime.now(UTC) - datetime.fromisoformat(row["oldest"])).total_seconds())

    def list(self, limit: int = 50, status: TaskStatus | None = None) -> list[TaskRecord]:
        with self._connect() as connection:
            if status is None:
                rows = connection.execute(
                    "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM tasks WHERE status=? ORDER BY created_at DESC LIMIT ?",
                    (status.value, limit),
                ).fetchall()
        return [self._to_record(row) for row in rows]

    # ------------------------------------------------------------------ claiming

    def claim_next(
        self, worker_id: str, lease_seconds: int = 30, actor: str = SYSTEM_ACTOR,
        *, region: str | None = None, route_regions: bool = False,
    ) -> TaskRecord | None:
        """Atomically claim one queued/ready task or reclaim an expired worker lease.

        Reclaiming counts as a recovery; a task that keeps losing its worker is moved to
        REQUIRES_ATTENTION (dead-letter) instead of being retried forever.

        With `route_regions` (remote workers), a task carrying `region:<name>` constraints is
        offered only to workers in one of those regions; unconstrained tasks go anywhere.
        """
        if not worker_id or len(worker_id) > 128:
            raise ValueError("worker_id must contain 1 to 128 characters")
        if not 5 <= lease_seconds <= 300:
            raise ValueError("lease_seconds must be between 5 and 300")
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        claimed_id: str | None = None
        recovered = False
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM tasks
                WHERE status IN (?, ?) OR (status = ? AND lease_expires_at <= ?)
                ORDER BY created_at ASC LIMIT 50
                """,
                (
                    TaskStatus.PLANNING.value, TaskStatus.READY.value,
                    TaskStatus.RUNNING.value, now.isoformat(),
                ),
            ).fetchall()
            for row in rows:
                if route_regions:
                    wanted = {
                        c[len("region:"):] for c in json.loads(row["constraints_json"])
                        if isinstance(c, str) and c.startswith("region:")
                    }
                    if wanted and region not in wanted:
                        continue
                deadline = (
                    datetime.fromisoformat(row["deadline_at"]) if row["deadline_at"] else None
                )
                started = (
                    datetime.fromisoformat(row["started_at"]) if row["started_at"] else None
                )
                if deadline and deadline <= now:
                    self._transition(
                        connection, row, TaskStatus.EXPIRED, SYSTEM_ACTOR,
                        "Task deadline expired before worker claim.", "task.expired",
                        lease_expires_at=None, worker_id=None,
                    )
                    continue
                if started and (now - started).total_seconds() >= row["max_runtime_seconds"]:
                    self._transition(
                        connection, row, TaskStatus.FAILED, SYSTEM_ACTOR,
                        "Task exceeded its maximum runtime.", "task.budget_exceeded",
                        lease_expires_at=None, worker_id=None,
                    )
                    continue
                recovering = row["status"] == TaskStatus.RUNNING.value
                recoveries = row["recoveries"] + (1 if recovering else 0)
                if recovering and recoveries > row["max_recoveries"]:
                    self._transition(
                        connection, row, TaskStatus.REQUIRES_ATTENTION, SYSTEM_ACTOR,
                        "Worker lease expired too many times; moved to the dead-letter state.",
                        "task.dead_lettered", {"recoveries": recoveries},
                        lease_expires_at=None, worker_id=None,
                    )
                    continue
                self._transition(
                    connection, row, TaskStatus.RUNNING, actor,
                    "Claimed by worker; execution is bounded by lease, deadline and step budget.",
                    "task.recovered" if recovering else "task.claimed",
                    {"worker_id": worker_id, "lease_seconds": lease_seconds,
                     "recoveries": recoveries},
                    worker_id=worker_id, lease_expires_at=lease_until.isoformat(),
                    started_at=row["started_at"] or now.isoformat(),
                    recoveries=recoveries, pending_step=None,
                )
                claimed_id = row["id"]
                recovered = recovering
                break
            connection.commit()
        if claimed_id is None:
            return None
        claimed = self.get(UUID(claimed_id))
        if claimed is not None:
            self._audit(
                "task.recovered" if recovered else "task.claimed",
                claimed.id,
                {"worker_id": worker_id, "lease_seconds": lease_seconds},
                actor,
            )
        return claimed

    # ------------------------------------------------------------ lease handling

    @staticmethod
    def _load_owned(
        connection: sqlite3.Connection,
        task_id: UUID,
        worker_id: str,
        now: datetime,
        statuses: tuple[TaskStatus, ...] = (TaskStatus.RUNNING,),
    ) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM tasks WHERE id=?", (str(task_id),)).fetchone()
        if row is None:
            connection.rollback()
            raise KeyError("Task not found")
        if TaskStatus(row["status"]) not in statuses or row["worker_id"] != worker_id:
            connection.rollback()
            raise PermissionError("Worker does not own an active task lease")
        if row["lease_expires_at"] and datetime.fromisoformat(row["lease_expires_at"]) <= now:
            # The worker lost ownership; the task stays claimable so claim_next recovers it.
            connection.rollback()
            raise PermissionError("Worker lease expired; the task may be reclaimed")
        return row

    def _enforce_budgets(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
        now: datetime,
        actor: str,
        check_steps: bool,
    ) -> str | None:
        """Fail/expire the task if a budget is exhausted; return the reason or None."""
        started = datetime.fromisoformat(row["started_at"]) if row["started_at"] else now
        deadline = datetime.fromisoformat(row["deadline_at"]) if row["deadline_at"] else None
        if deadline is not None and deadline <= now:
            reason = "Task deadline expired before completion."
            self._transition(
                connection, row, TaskStatus.EXPIRED, actor, reason, "task.budget_exceeded",
                {"budget": "deadline"}, lease_expires_at=None,
            )
            return reason
        if (now - started).total_seconds() >= row["max_runtime_seconds"]:
            reason = "Task exceeded its maximum runtime."
            self._transition(
                connection, row, TaskStatus.FAILED, actor, reason, "task.budget_exceeded",
                {"budget": "runtime"}, lease_expires_at=None,
            )
            return reason
        if check_steps and row["steps_completed"] + 1 > row["max_steps"]:
            reason = "Task exceeded its step budget."
            self._transition(
                connection, row, TaskStatus.FAILED, actor, reason, "task.budget_exceeded",
                {"budget": "steps"}, lease_expires_at=None,
            )
            return reason
        return None

    def _lease_operation(
        self,
        task_id: UUID,
        worker_id: str,
        lease_seconds: int,
        actor: str,
        count_step: bool,
    ) -> TaskRecord:
        if not 5 <= lease_seconds <= 300:
            raise ValueError("lease_seconds must be between 5 and 300")
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        reason: str | None = None
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._load_owned(connection, task_id, worker_id, now)
            reason = self._enforce_budgets(connection, row, now, actor, count_step)
            if reason is None:
                increment = 1 if count_step else 0
                connection.execute(
                    "UPDATE tasks SET lease_expires_at=?, updated_at=?, "
                    "steps_completed=steps_completed+?, note=? WHERE id=?",
                    (
                        lease_until.isoformat(), now.isoformat(), increment,
                        "Worker heartbeat accepted; one bounded progress step recorded."
                        if count_step else "Worker lease extended.",
                        str(task_id),
                    ),
                )
                self._record_event(
                    connection, str(task_id), "task.heartbeat", actor,
                    {"worker_id": worker_id, "counted_step": count_step},
                )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        if reason is not None:
            self._audit("task.budget_exceeded", task_id, {"worker_id": worker_id}, actor)
            raise TimeoutError(task.note)
        self._audit("task.heartbeat", task_id, {
            "worker_id": worker_id, "steps_completed": task.steps_completed,
        }, actor)
        return task

    def heartbeat(
        self, task_id: UUID, worker_id: str, lease_seconds: int = 30,
        actor: str = SYSTEM_ACTOR,
    ) -> TaskRecord:
        """Extend the lease and record one bounded progress step (remote-worker API)."""
        return self._lease_operation(task_id, worker_id, lease_seconds, actor, count_step=True)

    def extend_lease(
        self, task_id: UUID, worker_id: str, lease_seconds: int = 30,
        actor: str = SYSTEM_ACTOR,
    ) -> TaskRecord:
        """Extend the lease and enforce deadline/runtime without counting a step."""
        return self._lease_operation(task_id, worker_id, lease_seconds, actor, count_step=False)

    def finish(
        self, task_id: UUID, worker_id: str, succeeded: bool,
        error_code: str | None = None, actor: str = SYSTEM_ACTOR,
    ) -> TaskRecord:
        """Terminal report from a remote worker that executed the task itself."""
        now = datetime.now(UTC)
        status = TaskStatus.SUCCEEDED if succeeded else TaskStatus.FAILED
        note = (
            "Worker reported successful completion."
            if succeeded else f"Worker failed with code: {error_code or 'unspecified'}."
        )
        reason: str | None = None
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._load_owned(connection, task_id, worker_id, now)
            reason = self._enforce_budgets(connection, row, now, actor, check_steps=False)
            if reason is None:
                self._transition(
                    connection, row, status, actor, note,
                    "task.succeeded" if succeeded else "task.failed",
                    {"worker_id": worker_id, "error_code": error_code},
                    lease_expires_at=None,
                )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        if reason is not None:
            self._audit("task.budget_exceeded", task_id, {"worker_id": worker_id}, actor)
            raise TimeoutError(task.note)
        self._audit("task.succeeded" if succeeded else "task.failed", task_id, {
            "worker_id": worker_id, "error_code": error_code,
        }, actor)
        return task

    def cancel(self, task_id: UUID, actor: str = SYSTEM_ACTOR) -> TaskRecord | None:
        """Cancel before or during execution; the worker notices at its next step boundary."""
        note = "Cancelled; worker lease revoked and further completion is rejected."
        cancelled_worker: str | None = None
        cancelled = False
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE id=?", (str(task_id),)
            ).fetchone()
            if row is not None and TaskStatus(row["status"]) in CANCELLABLE:
                cancelled_worker = row["worker_id"]
                self._transition(
                    connection, row, TaskStatus.CANCELLED, actor, note, "task.cancelled",
                    {"worker_id": cancelled_worker},
                    lease_expires_at=None, worker_id=None, pending_step=None,
                )
                cancelled = True
            connection.commit()
        task = self.get(task_id)
        if task is not None and cancelled:
            self._audit("task.cancelled", task_id, {"worker_id": cancelled_worker}, actor)
        return task

    # -------------------------------------------------------- plans and step state

    def get_plan(self, task_id: UUID) -> Plan | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT plan_json FROM tasks WHERE id=?", (str(task_id),)
            ).fetchone()
        if row is None or not row["plan_json"]:
            return None
        return Plan.model_validate_json(row["plan_json"])

    def set_plan(
        self, task_id: UUID, worker_id: str, plan: Plan, actor: str = SYSTEM_ACTOR
    ) -> None:
        """Persist the plan and create one pending step row per step (idempotent)."""
        now = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._load_owned(connection, task_id, worker_id, now)
            existing = connection.execute(
                "SELECT COUNT(*) AS n FROM task_steps WHERE task_id=?", (str(task_id),)
            ).fetchone()["n"]
            if existing == 0:
                connection.execute(
                    "UPDATE tasks SET plan_json=?, updated_at=? WHERE id=?",
                    (plan.model_dump_json(), now.isoformat(), str(task_id)),
                )
                for position, step in enumerate(plan.steps):
                    connection.execute(
                        "INSERT INTO task_steps (task_id, step_id, position, status) "
                        "VALUES (?, ?, ?, 'pending')",
                        (str(task_id), step.id, position),
                    )
                self._record_event(
                    connection, row["id"], "plan.created", actor,
                    {"planner": plan.planner, "steps": len(plan.steps),
                     "unsupported": plan.unsupported_reason is not None},
                )
            connection.commit()

    def steps(self, task_id: UUID) -> Rows:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM task_steps WHERE task_id=? ORDER BY position ASC",
                (str(task_id),),
            ).fetchall()
        return [
            {
                "step_id": row["step_id"],
                "position": row["position"],
                "status": row["status"],
                "attempts": row["attempts"],
                "approval_id": row["approval_id"],
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
                "evidence": json.loads(row["evidence_json"]) if row["evidence_json"] else None,
                "error": row["error"],
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
            }
            for row in rows
        ]

    def begin_step(
        self, task_id: UUID, worker_id: str, step_id: str, actor: str = SYSTEM_ACTOR
    ) -> int:
        """Mark a step running (enforcing the step budget) and return its attempt number."""
        now = datetime.now(UTC)
        reason: str | None = None
        attempt = 0
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._load_owned(connection, task_id, worker_id, now)
            reason = self._enforce_budgets(connection, row, now, actor, check_steps=True)
            if reason is None:
                step = connection.execute(
                    "SELECT * FROM task_steps WHERE task_id=? AND step_id=?",
                    (str(task_id), step_id),
                ).fetchone()
                if step is None:
                    connection.rollback()
                    raise KeyError(f"Unknown step: {step_id}")
                attempt = step["attempts"] + 1
                connection.execute(
                    "UPDATE task_steps SET status='running', attempts=?, started_at=?, "
                    "error=NULL WHERE task_id=? AND step_id=?",
                    (attempt, now.isoformat(), str(task_id), step_id),
                )
                self._record_event(
                    connection, str(task_id), "step.started", actor,
                    {"step_id": step_id, "attempt": attempt},
                )
            connection.commit()
        if reason is not None:
            self._audit("task.budget_exceeded", task_id, {"worker_id": worker_id}, actor)
            raise TimeoutError(reason)
        return attempt

    def complete_step(
        self,
        task_id: UUID,
        worker_id: str,
        step_id: str,
        result: object,
        evidence: dict[str, object],
        actor: str = SYSTEM_ACTOR,
    ) -> None:
        now = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._load_owned(connection, task_id, worker_id, now)
            connection.execute(
                "UPDATE task_steps SET status='succeeded', result_json=?, evidence_json=?, "
                "error=NULL, finished_at=? WHERE task_id=? AND step_id=?",
                (
                    json.dumps(result, default=str), json.dumps(evidence, default=str),
                    now.isoformat(), str(task_id), step_id,
                ),
            )
            connection.execute(
                "UPDATE tasks SET steps_completed=steps_completed+1, updated_at=? WHERE id=?",
                (now.isoformat(), str(task_id)),
            )
            self._record_event(
                connection, str(task_id), "step.succeeded", actor,
                {"step_id": step_id, "evidence": evidence},
            )
            connection.commit()

    def fail_step(
        self,
        task_id: UUID,
        worker_id: str,
        step_id: str,
        error: str,
        retry_in_seconds: float | None,
        actor: str = SYSTEM_ACTOR,
    ) -> None:
        """Record a failed attempt; `retry_in_seconds` marks it as scheduled for retry."""
        now = datetime.now(UTC)
        status = "pending" if retry_in_seconds is not None else "failed"
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._load_owned(connection, task_id, worker_id, now)
            connection.execute(
                "UPDATE task_steps SET status=?, error=?, finished_at=? "
                "WHERE task_id=? AND step_id=?",
                (status, error[:500], now.isoformat(), str(task_id), step_id),
            )
            self._record_event(
                connection, str(task_id),
                "step.retry_scheduled" if retry_in_seconds is not None else "step.failed",
                actor,
                {"step_id": step_id, "error": error[:500], "retry_in_seconds": retry_in_seconds},
            )
            connection.commit()

    def interrupted_steps(self, task_id: UUID) -> StepIds:
        """Steps left 'running' by a crashed worker; their side effects are unknown."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT step_id FROM task_steps WHERE task_id=? AND status='running'",
                (str(task_id),),
            ).fetchall()
        return [row["step_id"] for row in rows]

    # ----------------------------------------- approvals, pauses and terminal states

    def _owned_transition(
        self,
        task_id: UUID,
        owner: str,
        target: TaskStatus,
        note: str,
        event_type: str,
        actor: str,
        details: dict[str, object] | None = None,
        statuses: tuple[TaskStatus, ...] = (TaskStatus.RUNNING,),
        **fields: object,
    ) -> TaskRecord:
        now = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._load_owned(connection, task_id, owner, now, statuses)
            self._transition(
                connection, row, target, actor, note, event_type, details, **fields
            )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        self._audit(event_type, task_id, {"worker_id": owner, **(details or {})}, actor)
        return task

    def pause_for_approval(
        self, task_id: UUID, worker_id: str, step_id: str, actor: str = SYSTEM_ACTOR
    ) -> TaskRecord:
        """Release the lease and wait for an operator decision on one step."""
        now = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._load_owned(connection, task_id, worker_id, now)
            connection.execute(
                "UPDATE task_steps SET status='awaiting_approval', approval_id=NULL "
                "WHERE task_id=? AND step_id=?",
                (str(task_id), step_id),
            )
            self._transition(
                connection, row, TaskStatus.AWAITING_APPROVAL, actor,
                f"Step {step_id} needs an exact one-time approval before it can run.",
                "task.awaiting_approval", {"step_id": step_id},
                worker_id=None, lease_expires_at=None, pending_step=step_id,
            )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        self._audit("task.awaiting_approval", task_id, {"step_id": step_id}, actor)
        return task

    def approve_step(
        self, task_id: UUID, step_id: str, approval_id: UUID, actor: str
    ) -> TaskRecord:
        """Attach an issued approval to the pending step and make the task claimable."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE id=?", (str(task_id),)
            ).fetchone()
            if row is None:
                connection.rollback()
                raise KeyError("Task not found")
            if (
                row["status"] != TaskStatus.AWAITING_APPROVAL.value
                or row["pending_step"] != step_id
            ):
                connection.rollback()
                raise PermissionError("Task is not waiting for approval of this step")
            connection.execute(
                "UPDATE task_steps SET approval_id=?, status='pending' "
                "WHERE task_id=? AND step_id=?",
                (str(approval_id), str(task_id), step_id),
            )
            self._transition(
                connection, row, TaskStatus.READY, actor,
                f"Step {step_id} approved; waiting for a worker.", "task.step_approved",
                {"step_id": step_id, "approval_id": str(approval_id)}, pending_step=None,
            )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        self._audit(
            "task.step_approved", task_id,
            {"step_id": step_id, "approval_id": str(approval_id)}, actor,
        )
        return task

    def reject_step(
        self, task_id: UUID, step_id: str, actor: str, reason: str | None = None
    ) -> TaskRecord:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE id=?", (str(task_id),)
            ).fetchone()
            if row is None:
                connection.rollback()
                raise KeyError("Task not found")
            if (
                row["status"] != TaskStatus.AWAITING_APPROVAL.value
                or row["pending_step"] != step_id
            ):
                connection.rollback()
                raise PermissionError("Task is not waiting for approval of this step")
            connection.execute(
                "UPDATE task_steps SET status='rejected', error=? WHERE task_id=? AND step_id=?",
                ((reason or "Rejected by operator")[:500], str(task_id), step_id),
            )
            self._transition(
                connection, row, TaskStatus.CANCELLED, actor,
                f"Step {step_id} was rejected; the task was cancelled.", "task.step_rejected",
                {"step_id": step_id, "reason": reason}, pending_step=None,
            )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        self._audit("task.step_rejected", task_id, {"step_id": step_id, "reason": reason}, actor)
        return task

    def step_approval_id(self, task_id: UUID, step_id: str) -> UUID | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT approval_id FROM task_steps WHERE task_id=? AND step_id=?",
                (str(task_id), step_id),
            ).fetchone()
        return UUID(row["approval_id"]) if row and row["approval_id"] else None

    def clear_step_approval(self, task_id: UUID, step_id: str) -> None:
        """Forget a consumed approval so a retry cannot reuse it."""
        with self._connect() as connection:
            connection.execute(
                "UPDATE task_steps SET approval_id=NULL WHERE task_id=? AND step_id=?",
                (str(task_id), step_id),
            )

    def release(
        self, task_id: UUID, worker_id: str, note: str, event_type: str,
        actor: str = SYSTEM_ACTOR,
    ) -> TaskRecord:
        """Give the task back to the queue (for example while the emergency stop is active)."""
        return self._owned_transition(
            task_id, worker_id, TaskStatus.READY, note, event_type, actor,
            worker_id=None, lease_expires_at=None,
        )

    def release_worker_tasks(
        self, worker_id: str, note: str, event_type: str, actor: str = SYSTEM_ACTOR
    ) -> int:
        """Return every running task leased to `worker_id` to the queue (revocation, stop)."""
        released: list[str] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT * FROM tasks WHERE status=? AND worker_id=?",
                (TaskStatus.RUNNING.value, worker_id),
            ).fetchall()
            for row in rows:
                self._transition(
                    connection, row, TaskStatus.READY, actor, note, event_type,
                    {"worker_id": worker_id}, worker_id=None, lease_expires_at=None,
                )
                released.append(row["id"])
            connection.commit()
        for task_id in released:
            self._audit(event_type, UUID(task_id), {"worker_id": worker_id}, actor)
        return len(released)

    def require_attention(
        self, task_id: UUID, worker_id: str, note: str, actor: str = SYSTEM_ACTOR,
        details: dict[str, object] | None = None,
    ) -> TaskRecord:
        """Dead-letter a task whose outcome needs a human decision."""
        return self._owned_transition(
            task_id, worker_id, TaskStatus.REQUIRES_ATTENTION, note,
            "task.requires_attention", actor, details,
            statuses=(TaskStatus.RUNNING, TaskStatus.VERIFYING),
            worker_id=None, lease_expires_at=None,
        )

    def requeue(self, task_id: UUID, actor: str) -> TaskRecord:
        """Operator action: return a dead-lettered task to the queue with fresh recovery budget."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE id=?", (str(task_id),)
            ).fetchone()
            if row is None:
                connection.rollback()
                raise KeyError("Task not found")
            self._transition(
                connection, row, TaskStatus.READY, actor,
                "Requeued by an operator.", "task.requeued",
                recoveries=0, worker_id=None, lease_expires_at=None,
            )
            connection.execute(
                "UPDATE task_steps SET status='pending' WHERE task_id=? AND status='running'",
                (str(task_id),),
            )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        self._audit("task.requeued", task_id, {}, actor)
        return task

    def begin_verification(
        self, task_id: UUID, worker_id: str, actor: str = SYSTEM_ACTOR
    ) -> TaskRecord:
        return self._owned_transition(
            task_id, worker_id, TaskStatus.VERIFYING,
            "All steps ran; verifying acceptance checks.", "task.verifying", actor,
        )

    def complete_task(
        self,
        task_id: UUID,
        worker_id: str,
        result: dict[str, object],
        actor: str = SYSTEM_ACTOR,
    ) -> TaskRecord:
        """Mark success; only valid after verification passed (VERIFYING -> SUCCEEDED)."""
        return self._owned_transition(
            task_id, worker_id, TaskStatus.SUCCEEDED,
            "Verified: every step passed its acceptance checks.", "task.succeeded", actor,
            {"steps": result.get("steps_succeeded")},
            statuses=(TaskStatus.VERIFYING,),
            lease_expires_at=None, result_json=json.dumps(result, default=str),
        )

    def fail_task(
        self,
        task_id: UUID,
        worker_id: str,
        note: str,
        error_code: str,
        actor: str = SYSTEM_ACTOR,
        result: dict[str, object] | None = None,
    ) -> TaskRecord:
        return self._owned_transition(
            task_id, worker_id, TaskStatus.FAILED, note, "task.failed", actor,
            {"error_code": error_code},
            statuses=(TaskStatus.RUNNING, TaskStatus.VERIFYING),
            lease_expires_at=None,
            result_json=json.dumps(result, default=str) if result else None,
        )

    def result(self, task_id: UUID) -> dict[str, object] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT result_json FROM tasks WHERE id=?", (str(task_id),)
            ).fetchone()
        return json.loads(row["result_json"]) if row and row["result_json"] else None

    def is_owned(self, task_id: UUID, worker_id: str) -> bool:
        """True while `worker_id` still holds a live lease (cancellation check)."""
        task = self.get(task_id)
        return (
            task is not None
            and task.status in {TaskStatus.RUNNING, TaskStatus.VERIFYING}
            and task.worker_id == worker_id
        )

    @staticmethod
    def _to_record(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=UUID(row["id"]), goal=row["goal"],
            constraints=json.loads(row["constraints_json"]),
            status=TaskStatus(row["status"]), created_at=row["created_at"],
            updated_at=row["updated_at"], note=row["note"],
            idempotency_key=row["idempotency_key"], deadline_at=row["deadline_at"],
            max_runtime_seconds=row["max_runtime_seconds"], max_steps=row["max_steps"],
            worker_id=row["worker_id"], lease_expires_at=row["lease_expires_at"],
            started_at=row["started_at"], finished_at=row["finished_at"],
            steps_completed=row["steps_completed"],
            recoveries=row["recoveries"], max_recoveries=row["max_recoveries"],
            pending_step=row["pending_step"],
        )
