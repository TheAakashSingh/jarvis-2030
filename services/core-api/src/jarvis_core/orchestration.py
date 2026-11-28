import json
import sqlite3
from pathlib import Path
from uuid import UUID

from jarvis_core.audit import AuditLog
from jarvis_core.schemas import TaskRecord, TaskStatus


class TaskOrchestrator:
    """Durable task intake and safe cancellation; it deliberately does not dispatch workers."""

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
                    note TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def accept(self, task: TaskRecord) -> TaskRecord:
        task.status = TaskStatus.PLANNING
        task.note = (
            "Persisted for planning. No external agent or tool has been invoked; "
            "worker dispatch remains disabled."
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tasks
                (id, goal, constraints_json, status, created_at, updated_at, note)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(task.id),
                    task.goal,
                    json.dumps(task.constraints),
                    task.status.value,
                    task.created_at.isoformat(),
                    task.updated_at.isoformat(),
                    task.note,
                ),
            )
        if self.audit_log is not None:
            self.audit_log.append(
                "task.accepted", "jarvis-core", str(task.id),
                {"goal_length": len(task.goal), "constraints_count": len(task.constraints)},
            )
        return task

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
        task = self.get(task_id)
        if task is None:
            return None
        if task.status in {
            TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED
        }:
            return task
        task.status = TaskStatus.CANCELLED
        task.note = "Cancelled before worker dispatch; no external action was running."
        from datetime import UTC, datetime

        task.updated_at = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ?, note = ? WHERE id = ?",
                (task.status.value, task.updated_at.isoformat(), task.note, str(task.id)),
            )
        if self.audit_log is not None:
            self.audit_log.append("task.cancelled", "jarvis-core", str(task.id))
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
        )
