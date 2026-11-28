import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from jarvis_core.audit import SYSTEM_ACTOR, AuditLog
from jarvis_core.schemas import TaskRecord, TaskStatus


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

    def accept(self, task: TaskRecord, actor: str = SYSTEM_ACTOR) -> TaskRecord:
        if task.idempotency_key:
            existing = self.get_by_idempotency_key(task.idempotency_key)
            if existing is not None:
                if not self._same_request(existing, task):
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
                     steps_completed)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        str(task.id), task.goal, json.dumps(task.constraints),
                        task.status.value, task.created_at.isoformat(),
                        task.updated_at.isoformat(), task.note, task.idempotency_key,
                        task.deadline_at.isoformat() if task.deadline_at else None,
                        task.max_runtime_seconds, task.max_steps,
                    ),
                )
        except sqlite3.IntegrityError:
            if task.idempotency_key:
                existing = self.get_by_idempotency_key(task.idempotency_key)
                if existing is not None:
                    if self._same_request(existing, task):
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

    @staticmethod
    def _same_request(existing: TaskRecord, incoming: TaskRecord) -> bool:
        return (
            existing.goal == incoming.goal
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

    def list(self, limit: int = 50) -> list[TaskRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._to_record(row) for row in rows]

    def claim_next(
        self, worker_id: str, lease_seconds: int = 30, actor: str = SYSTEM_ACTOR
    ) -> TaskRecord | None:
        """Atomically claim one queued task or reclaim an expired worker lease."""
        if not worker_id or len(worker_id) > 128:
            raise ValueError("worker_id must contain 1 to 128 characters")
        if not 5 <= lease_seconds <= 300:
            raise ValueError("lease_seconds must be between 5 and 300")
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        claimed: TaskRecord | None = None
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM tasks
                WHERE status = ? OR (status = ? AND lease_expires_at <= ?)
                ORDER BY created_at ASC LIMIT 50
                """,
                (TaskStatus.PLANNING.value, TaskStatus.RUNNING.value, now.isoformat()),
            ).fetchall()
            for row in rows:
                deadline = (
                    datetime.fromisoformat(row["deadline_at"]) if row["deadline_at"] else None
                )
                started = datetime.fromisoformat(row["started_at"]) if row["started_at"] else None
                if deadline and deadline <= now:
                    connection.execute(
                        "UPDATE tasks SET status=?, updated_at=?, finished_at=?, note=? WHERE id=?",
                        (TaskStatus.FAILED.value, now.isoformat(), now.isoformat(),
                         "Task deadline expired before worker claim.", row["id"]),
                    )
                    continue
                if started and (now - started).total_seconds() >= row["max_runtime_seconds"]:
                    connection.execute(
                        (
                            "UPDATE tasks SET status=?, updated_at=?, finished_at=?, "
                            "lease_expires_at=NULL, note=? WHERE id=?"
                        ),
                        (TaskStatus.FAILED.value, now.isoformat(), now.isoformat(),
                         "Task exceeded its maximum runtime.", row["id"]),
                    )
                    continue
                connection.execute(
                    """
                    UPDATE tasks SET status=?, worker_id=?, lease_expires_at=?,
                        started_at=COALESCE(started_at, ?), updated_at=?, note=?
                    WHERE id=?
                    """,
                    (TaskStatus.RUNNING.value, worker_id, lease_until.isoformat(),
                     now.isoformat(), now.isoformat(),
                     "Claimed by worker; execution is bounded by lease, deadline and step budget.",
                     row["id"]),
                )
                claimed_row = connection.execute(
                    "SELECT * FROM tasks WHERE id=?", (row["id"],)
                ).fetchone()
                claimed = self._to_record(claimed_row)
                break
            connection.commit()
        if claimed is not None:
            self._audit("task.claimed", claimed.id, {
                "worker_id": worker_id, "lease_seconds": lease_seconds,
            }, actor)
        return claimed

    def heartbeat(
        self, task_id: UUID, worker_id: str, lease_seconds: int = 30,
        actor: str = SYSTEM_ACTOR,
    ) -> TaskRecord:
        if not 5 <= lease_seconds <= 300:
            raise ValueError("lease_seconds must be between 5 and 300")
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=lease_seconds)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM tasks WHERE id=?", (str(task_id),)).fetchone()
            if row is None:
                connection.rollback()
                raise KeyError("Task not found")
            if row["status"] != TaskStatus.RUNNING.value or row["worker_id"] != worker_id:
                connection.rollback()
                raise PermissionError("Worker does not own an active task lease")
            if datetime.fromisoformat(row["lease_expires_at"]) <= now:
                # An expired lease means this worker lost ownership; the task stays
                # claimable so claim_next can recover it. It is not a budget failure.
                connection.rollback()
                raise PermissionError("Worker lease expired; the task may be reclaimed")
            started = datetime.fromisoformat(row["started_at"])
            deadline = datetime.fromisoformat(row["deadline_at"]) if row["deadline_at"] else None
            expired = (
                (deadline is not None and deadline <= now)
                or (now - started).total_seconds() >= row["max_runtime_seconds"]
                or row["steps_completed"] + 1 > row["max_steps"]
            )
            if expired:
                reason = "Task deadline, runtime or step budget exceeded."
                connection.execute(
                    (
                        "UPDATE tasks SET status=?, updated_at=?, finished_at=?, "
                        "lease_expires_at=NULL, note=? WHERE id=?"
                    ),
                    (
                        TaskStatus.FAILED.value, now.isoformat(), now.isoformat(),
                        reason, str(task_id),
                    ),
                )
            else:
                connection.execute(
                    (
                        "UPDATE tasks SET lease_expires_at=?, updated_at=?, "
                        "steps_completed=steps_completed+1, note=? WHERE id=?"
                    ),
                    (
                        lease_until.isoformat(), now.isoformat(),
                        "Worker heartbeat accepted; one bounded progress step recorded.",
                        str(task_id),
                    ),
                )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        if task.status == TaskStatus.FAILED:
            self._audit("task.budget_exceeded", task_id, {"worker_id": worker_id}, actor)
            raise TimeoutError(task.note)
        self._audit("task.heartbeat", task_id, {
            "worker_id": worker_id, "steps_completed": task.steps_completed,
        }, actor)
        return task

    def finish(
        self, task_id: UUID, worker_id: str, succeeded: bool,
        error_code: str | None = None, actor: str = SYSTEM_ACTOR,
    ) -> TaskRecord:
        now = datetime.now(UTC)
        status = TaskStatus.SUCCEEDED if succeeded else TaskStatus.FAILED
        note = (
            "Worker reported successful completion."
            if succeeded else f"Worker failed with code: {error_code or 'unspecified'}."
        )
        budget_exceeded = False
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM tasks WHERE id=?", (str(task_id),)).fetchone()
            if row is None:
                connection.rollback()
                raise KeyError("Task not found")
            if row["status"] != TaskStatus.RUNNING.value or row["worker_id"] != worker_id:
                connection.rollback()
                raise PermissionError("Worker does not own an active task lease")
            if datetime.fromisoformat(row["lease_expires_at"]) <= now:
                connection.rollback()
                raise PermissionError("Worker lease expired; the task may be reclaimed")
            deadline = datetime.fromisoformat(row["deadline_at"]) if row["deadline_at"] else None
            started = datetime.fromisoformat(row["started_at"])
            if (
                (deadline is not None and deadline <= now)
                or (now - started).total_seconds() >= row["max_runtime_seconds"]
            ):
                budget_exceeded = True
                connection.execute(
                    """
                    UPDATE tasks SET status=?, updated_at=?, finished_at=?,
                        lease_expires_at=NULL, note=? WHERE id=?
                    """,
                    (TaskStatus.FAILED.value, now.isoformat(), now.isoformat(),
                     "Task deadline or runtime budget expired before completion.",
                     str(task_id)),
                )
            else:
                connection.execute(
                    """
                    UPDATE tasks SET status=?, updated_at=?, finished_at=?, lease_expires_at=NULL,
                        note=? WHERE id=? AND status=? AND worker_id=?
                    """,
                    (status.value, now.isoformat(), now.isoformat(), note, str(task_id),
                     TaskStatus.RUNNING.value, worker_id),
                )
            connection.commit()
        task = self.get(task_id)
        if task is None:
            raise KeyError("Task not found")
        if budget_exceeded:
            self._audit("task.budget_exceeded", task_id, {"worker_id": worker_id}, actor)
            raise TimeoutError(task.note)
        self._audit("task.succeeded" if succeeded else "task.failed", task_id, {
            "worker_id": worker_id, "error_code": error_code,
        }, actor)
        return task

    def cancel(self, task_id: UUID, actor: str = SYSTEM_ACTOR) -> TaskRecord | None:
        now = datetime.now(UTC)
        note = "Cancelled; worker lease revoked and further completion is rejected."
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE tasks SET status=?, updated_at=?, finished_at=?,
                    lease_expires_at=NULL, note=?
                WHERE id=? AND status IN (?, ?, ?)
                """,
                (TaskStatus.CANCELLED.value, now.isoformat(), now.isoformat(), note,
                 str(task_id), TaskStatus.ACCEPTED.value, TaskStatus.PLANNING.value,
                 TaskStatus.RUNNING.value),
            )
            connection.commit()
        task = self.get(task_id)
        if task is not None and cursor.rowcount == 1:
            self._audit("task.cancelled", task_id, {"worker_id": task.worker_id}, actor)
        return task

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
        )
