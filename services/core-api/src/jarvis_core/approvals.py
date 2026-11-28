import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import BaseModel

from jarvis_core.security import ActionProposal


class ApprovalRecord(BaseModel):
    id: UUID
    action_digest: str
    approved_by: str
    created_at: datetime
    expires_at: datetime
    consumed_at: datetime | None = None


class ApprovalStore:
    """One-time approvals bound to an exact action; no unauthenticated API is exposed."""

    def __init__(self, database_path: str) -> None:
        self.database_path = database_path
        Path(database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    action_digest TEXT NOT NULL,
                    approved_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    consumed_at TEXT
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_approvals_digest ON approvals(action_digest)"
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

    @staticmethod
    def digest(action: ActionProposal) -> str:
        canonical = json.dumps(
            action.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def issue(
        self,
        action: ActionProposal,
        approved_by: str,
        ttl_seconds: int = 300,
    ) -> ApprovalRecord:
        if not approved_by.strip():
            raise ValueError("approved_by must identify the approving principal")
        if not 1 <= ttl_seconds <= 3600:
            raise ValueError("ttl_seconds must be between 1 and 3600")
        now = datetime.now(UTC)
        record = ApprovalRecord(
            id=uuid4(),
            action_digest=self.digest(action),
            approved_by=approved_by,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO approvals
                (id, action_digest, approved_by, created_at, expires_at, consumed_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (
                    str(record.id),
                    record.action_digest,
                    record.approved_by,
                    record.created_at.isoformat(),
                    record.expires_at.isoformat(),
                ),
            )
        return record

    def consume(self, approval_id: UUID, action: ActionProposal) -> bool:
        """Atomically consume approval only for the exact action before expiry."""
        now = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE approvals
                SET consumed_at = ?
                WHERE id = ?
                  AND action_digest = ?
                  AND consumed_at IS NULL
                  AND expires_at > ?
                """,
                (
                    now.isoformat(),
                    str(approval_id),
                    self.digest(action),
                    now.isoformat(),
                ),
            )
            connection.commit()
        return cursor.rowcount == 1

    def get(self, approval_id: UUID) -> ApprovalRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM approvals WHERE id = ?", (str(approval_id),)
            ).fetchone()
        if row is None:
            return None
        return ApprovalRecord(
            id=UUID(row["id"]),
            action_digest=row["action_digest"],
            approved_by=row["approved_by"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            consumed_at=row["consumed_at"],
        )
