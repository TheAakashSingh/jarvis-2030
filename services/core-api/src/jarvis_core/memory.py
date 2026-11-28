import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

MEMORY_KIND_PATTERN = "^(working|episodic|semantic|procedural|preference)$"
RETENTION_PATTERN = "^(session|standard|long_term)$"


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    kind: str = Field(default="episodic", pattern=MEMORY_KIND_PATTERN)
    source: str = Field(default="user", min_length=1, max_length=200)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    retention: str = Field(default="standard", pattern=RETENTION_PATTERN)


class SQLiteMemoryStore:
    """Local MVP memory store with source/confidence metadata; semantic search is not included."""

    def __init__(self, database_path: str) -> None:
        self.database_path = database_path
        Path(database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    source TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    retention TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.commit()
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def add(self, record: MemoryCreate) -> dict[str, Any]:
        created_at = datetime.now(UTC).isoformat()
        connection = self._connect()
        try:
            cursor = connection.execute(
                """INSERT INTO memories
                   (content, kind, source, confidence, retention, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (record.content, record.kind, record.source, record.confidence,
                 record.retention, created_at),
            )
            memory_id = cursor.lastrowid
            connection.commit()
        finally:
            connection.close()
        return {"id": memory_id, **record.model_dump(), "created_at": created_at}

    def export_all(self, limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM memories ORDER BY id ASC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    def delete(self, memory_id: int) -> bool:
        connection = self._connect()
        try:
            cursor = connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            connection.commit()
            return cursor.rowcount == 1
        finally:
            connection.close()

    def search(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if query:
                rows = connection.execute(
                    """SELECT * FROM memories WHERE content LIKE ?
                       ORDER BY id DESC LIMIT ?""",
                    (f"%{query}%", limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM memories ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()


def build_memory_store(database_path: str, database_url: str | None = None):
    if database_url:
        from jarvis_core.storage import SQLAlchemyMemoryStore

        return SQLAlchemyMemoryStore(database_url)
    return SQLiteMemoryStore(database_path)
