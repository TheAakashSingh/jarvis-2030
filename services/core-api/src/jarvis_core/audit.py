import datetime  # noqa: I001
import hashlib
import json
import pathlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
import typing


GENESIS_HASH = "0" * 64
# Actor recorded only for events the core itself originates (startup, expiry sweeps).
# Request-driven events must carry the authenticated principal instead.
SYSTEM_ACTOR = "jarvis-core"


class AuditLog:
    """Append-only, hash-chained local audit log with tamper verification."""

    def __init__(self, database_path: str) -> None:
        self.database_path = database_path
        pathlib.Path(database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL UNIQUE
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

    @staticmethod
    def _hash(payload: dict[str, typing.Any]) -> str:
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def append(
        self,
        event_type: str,
        actor: str,
        subject: str,
        details: dict[str, typing.Any] | None = None,
    ) -> dict[str, typing.Any]:
        if not event_type.strip() or not actor.strip() or not subject.strip():
            raise ValueError("event_type, actor and subject are required")
        details_json = json.dumps(
            details or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        created_at = datetime.datetime.now(datetime.UTC).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                "SELECT event_hash FROM audit_events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            previous_hash = previous["event_hash"] if previous else GENESIS_HASH
            sequence = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence FROM audit_events"
            ).fetchone()["next_sequence"]
            payload = {
                "sequence": sequence,
                "event_type": event_type,
                "actor": actor,
                "subject": subject,
                "details_json": details_json,
                "created_at": created_at,
                "previous_hash": previous_hash,
            }
            event_hash = self._hash(payload)
            connection.execute(
                """
                INSERT INTO audit_events
                (sequence, event_type, actor, subject, details_json, created_at,
                 previous_hash, event_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sequence, event_type, actor, subject, details_json,
                    created_at, previous_hash, event_hash,
                ),
            )
            connection.commit()
        return {**payload, "event_hash": event_hash}

    def events(
        self,
        limit: int = 100,
        after_sequence: int = 0,
        event_type: str | None = None,
        newest_first: bool = False,
    ) -> list[dict[str, typing.Any]]:
        """Return events (ascending by default), optionally filtered; details are decoded."""
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        query = (
            "SELECT sequence, event_type, actor, subject, details_json, created_at "
            "FROM audit_events WHERE sequence > ?"
        )
        parameters: list[typing.Any] = [after_sequence]
        if event_type is not None:
            query += " AND event_type = ?"
            parameters.append(event_type)
        query += f" ORDER BY sequence {'DESC' if newest_first else 'ASC'} LIMIT ?"
        parameters.append(limit)
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [
            {
                "sequence": row["sequence"],
                "event_type": row["event_type"],
                "actor": row["actor"],
                "subject": row["subject"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def verify(self) -> dict[str, typing.Any]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_events ORDER BY sequence ASC"
            ).fetchall()
        previous_hash = GENESIS_HASH
        for expected_sequence, row in enumerate(rows, start=1):
            payload = {
                "sequence": row["sequence"],
                "event_type": row["event_type"],
                "actor": row["actor"],
                "subject": row["subject"],
                "details_json": row["details_json"],
                "created_at": row["created_at"],
                "previous_hash": row["previous_hash"],
            }
            if row["sequence"] != expected_sequence:
                return {
                    "valid": False,
                    "events_checked": expected_sequence - 1,
                    "reason": "Audit sequence gap or reorder detected",
                }
            if row["previous_hash"] != previous_hash:
                return {
                    "valid": False,
                    "events_checked": expected_sequence - 1,
                    "reason": "Previous hash mismatch",
                }
            if self._hash(payload) != row["event_hash"]:
                return {
                    "valid": False,
                    "events_checked": expected_sequence - 1,
                    "reason": "Event content hash mismatch",
                }
            previous_hash = row["event_hash"]
        return {
            "valid": True,
            "events_checked": len(rows),
            "head_hash": previous_hash,
        }
