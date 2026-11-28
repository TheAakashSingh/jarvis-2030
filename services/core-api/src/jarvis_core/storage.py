import json
from datetime import UTC, datetime  # noqa: I001
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    insert,
    or_,
    select,
)
from sqlalchemy.engine import Engine

from jarvis_core.memory import REDACTED, EncryptionUnavailable, RetentionPolicy

memory_metadata = MetaData()
memories_table = Table(
    "memories",
    memory_metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("content", Text, nullable=False),
    Column("kind", String(32), nullable=False),
    Column("source", String(200), nullable=False),
    Column("confidence", Float, nullable=False),
    Column("retention", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("provenance", Text, nullable=False, server_default="{}"),
    Column("expires_at", DateTime(timezone=True), nullable=True),
    Column("sensitive", Boolean, nullable=False, server_default="0"),
)
memory_deletion_ledger = Table(
    "memory_deletion_ledger",
    memory_metadata,
    Column("memory_id", Integer, primary_key=True, autoincrement=False),
    Column("deleted_at", DateTime(timezone=True), nullable=False),
    Column("reason", String(32), nullable=False),
)


def normalize_database_url(database_url: str) -> str:
    """Prefer psycopg 3 explicitly for PostgreSQL URLs."""
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return database_url


def _present(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["created_at"] = item["created_at"].isoformat()
    if item.get("expires_at") is not None:
        item["expires_at"] = item["expires_at"].isoformat()
    item["provenance"] = json.loads(item["provenance"] or "{}")
    item["sensitive"] = bool(item["sensitive"])
    if item["sensitive"]:
        item["content"] = REDACTED
    return item


class SQLAlchemyMemoryStore:
    """SQLAlchemy-backed memory persistence; schema lifecycle is owned by Alembic.

    Provenance, retention expiry, purge and the deletion ledger match the SQLite store.
    Encryption at rest is not implemented here: sensitive writes are refused (fail closed).
    Backups of a PostgreSQL deployment are the operator's ``pg_dump`` responsibility.
    """

    def __init__(
        self,
        database_url: str,
        engine: Engine | None = None,
        retention: RetentionPolicy | None = None,
    ) -> None:
        if not database_url.strip():
            raise ValueError("database_url must not be empty")
        self.retention = retention or RetentionPolicy()
        self.engine = engine or create_engine(
            normalize_database_url(database_url),
            pool_pre_ping=True,
            connect_args={"check_same_thread": False}
            if database_url.startswith("sqlite:")
            else {},
        )

    def add(self, record: Any) -> dict[str, Any]:
        if getattr(record, "sensitive", False):
            raise EncryptionUnavailable(
                "sensitive memories are only supported by the encrypted SQLite store"
            )
        created_at = datetime.now(UTC)
        values = {
            "content": record.content,
            "kind": record.kind,
            "source": record.source,
            "confidence": record.confidence,
            "retention": record.retention,
            "created_at": created_at,
            "provenance": json.dumps(getattr(record, "provenance", {}), sort_keys=True),
            "expires_at": self.retention.expires_at(record.retention, created_at),
            "sensitive": False,
        }
        with self.engine.begin() as connection:
            result = connection.execute(insert(memories_table).values(**values))
            primary_key = result.inserted_primary_key
            if primary_key is None:
                raise RuntimeError("Database did not return a primary key for the new memory")
            memory_id = primary_key[0]
        return _present({"id": memory_id, **values})

    def _live(self) -> Any:
        return or_(
            memories_table.c.expires_at.is_(None),
            memories_table.c.expires_at > datetime.now(UTC),
        )

    def export_all(self, limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        statement = (
            select(memories_table)
            .where(self._live())
            .order_by(memories_table.c.id.asc())
            .limit(limit)
            .offset(offset)
        )
        with self.engine.connect() as connection:
            rows = connection.execute(statement).mappings().all()
        return [_present(row) for row in rows]

    def _delete(self, ids: list[int], reason: str) -> int:
        removed = 0
        now = datetime.now(UTC)
        with self.engine.begin() as connection:
            for memory_id in ids:
                result = connection.execute(
                    delete(memories_table).where(memories_table.c.id == memory_id)
                )
                if result.rowcount == 1:
                    removed += 1
                    connection.execute(
                        delete(memory_deletion_ledger).where(
                            memory_deletion_ledger.c.memory_id == memory_id
                        )
                    )
                    connection.execute(
                        insert(memory_deletion_ledger).values(
                            memory_id=memory_id, deleted_at=now, reason=reason
                        )
                    )
        return removed

    def delete(self, memory_id: int, reason: str = "user") -> bool:
        return self._delete([memory_id], reason) == 1

    def purge_expired(self) -> int:
        with self.engine.connect() as connection:
            ids = [
                row[0]
                for row in connection.execute(
                    select(memories_table.c.id).where(
                        memories_table.c.expires_at.is_not(None),
                        memories_table.c.expires_at <= datetime.now(UTC),
                    )
                )
            ]
        return self._delete(ids, "expired")

    def reveal(self, memory_id: int) -> dict[str, Any] | None:
        statement = select(memories_table).where(memories_table.c.id == memory_id, self._live())
        with self.engine.connect() as connection:
            row = connection.execute(statement).mappings().first()
        return None if row is None else _present(row)

    def indexable(self, limit: int = 5000) -> list[tuple[int, str]]:
        statement = (
            select(memories_table.c.id, memories_table.c.content)
            .where(memories_table.c.sensitive.is_(False), self._live())
            .order_by(memories_table.c.id.desc())
            .limit(limit)
        )
        with self.engine.connect() as connection:
            return [(row[0], row[1]) for row in connection.execute(statement)]

    def verify_deleted(self, memory_id: int) -> dict[str, Any]:
        with self.engine.connect() as connection:
            primary = connection.execute(
                select(memories_table.c.id).where(memories_table.c.id == memory_id)
            ).first() is not None
            ledger = connection.execute(
                select(memory_deletion_ledger).where(
                    memory_deletion_ledger.c.memory_id == memory_id
                )
            ).mappings().first()
        return {
            "id": memory_id, "in_primary_store": primary, "in_search_index": False,
            "in_cache": False,
            "ledger": None if ledger is None else {
                "deleted_at": ledger["deleted_at"].isoformat(), "reason": ledger["reason"]},
            "clean": not primary,
        }

    def search(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        statement = (
            select(memories_table)
            .where(self._live())
            .order_by(memories_table.c.id.desc())
            .limit(limit)
        )
        if query:
            statement = statement.where(
                memories_table.c.sensitive.is_(False),
                memories_table.c.content.ilike(f"%{query}%"),
            )
        with self.engine.connect() as connection:
            rows = connection.execute(statement).mappings().all()
        return [_present(row) for row in rows]
