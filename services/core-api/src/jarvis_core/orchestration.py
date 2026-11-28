import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from jarvis_core.audit import AuditLog
from jarvis_core.schemas import TaskRecord, TaskStatus


class IdempotencyConflict(ValueError):
    """An idempotency key was reused with a different task payload."""


class TaskOrchestrator:
    """Durable task intake and safe cancellation; worker dispatch is intentionally disabled."""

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
                    max_steps INTEGER NOT NULL DEFAULT 20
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

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def accept(self, task: TaskRecord) -> TaskRecord:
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
            "Persisted for planning. No external agent or tool has been invoked; "
            "worker dispatch remains disabled."
        )
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO tasks
                    (id, goal, constraints_json, status, created_at, updated_at, note,
                     idempotency_key, deadline_at, max_runtime_seconds, max_steps)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(task.id),
                        task.goal,
                        json.dumps(task.constraints),
                        task.status.value,
                        task.created_at.isoformat(),
                        task.updated_at.isoformat(),
                        task.note,
                        task.idempotency_key,
                        task.deadline_at.isoformat() if task.deadline_at else None,
                        task.max_runtime_seconds,
                        task.max_steps,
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
        if self.audit_log is not None:
            self.audit_log.append(
                "task.accepted", "jarvis-core", str(task.id),
                {
                    "goal_length": len(task.goal),
                    "constraints_count": len(task.constraints),
                    "idempotency_key_present": task.idempotency_key is not None,
                    "max_runtime_seconds": task.max_runtime_seconds,
                    "max_steps": task.max_steps,
                },
            )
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

    def cancel(self, task_id: UUID) -> TaskRecord | None:
        now = datetime.now(UTC)
        note = "Cancelled before worker dispatch; no external action was running."
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE tasks SET status = ?, updated_at = ?, note = ?
                WHERE id = ? AND status IN (?, ?)
                """,
                (
                    TaskStatus.CANCELLED.value,
                    now.isoformat(),
                    note,
                    str(task_id),
                    TaskStatus.ACCEPTED.value,
                    TaskStatus.PLANNING.value,
                ),
            )
            connection.commit()
        task = self.get(task_id)
        if task is not None and cursor.rowcount == 1 and self.audit_log is not None:
            self.audit_log.append("task.cancelled", "jarvis-core", str(task_id))
        return task

    @staticmethod
    def _to_record(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=UUID(row["id"]),
            goal=row["goal"],
            constraints=json.loads(row["constraints_json"]),
            status=TaskStatus(row["status"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            note=row["note"],
            idempotency_key=row["idempotency_key"],
            deadline_at=row["deadline_at"],
            max_runtime_seconds=row["max_runtime_seconds"],
            max_steps=row["max_steps"],
        )
