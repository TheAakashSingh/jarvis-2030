from datetime import UTC, datetime  # noqa: I001
from typing import Any

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    insert,
    select,
)
from sqlalchemy.engine import Engine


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
)


def normalize_database_url(database_url: str) -> str:
    """Prefer psycopg 3 explicitly for PostgreSQL URLs."""
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return database_url


class SQLAlchemyMemoryStore:
    """SQLAlchemy-backed memory persistence; schema lifecycle is owned by Alembic."""

    def __init__(self, database_url: str, engine: Engine | None = None) -> None:
        if not database_url.strip():
            raise ValueError("database_url must not be empty")
        self.engine = engine or create_engine(
            normalize_database_url(database_url),
            pool_pre_ping=True,
            connect_args={"check_same_thread": False}
            if database_url.startswith("sqlite:")
            else {},
        )

    def add(self, record: Any) -> dict[str, Any]:
        created_at = datetime.now(UTC)
        values = {
            "content": record.content,
            "kind": record.kind,
            "source": record.source,
            "confidence": record.confidence,
            "retention": record.retention,
            "created_at": created_at,
        }
        with self.engine.begin() as connection:
            result = connection.execute(insert(memories_table).values(**values))
            primary_key = result.inserted_primary_key
            if primary_key is None:
                raise RuntimeError("Database did not return a primary key for the new memory")
            memory_id = primary_key[0]
        return {
            "id": memory_id,
            **{key: value for key, value in values.items() if key != "created_at"},
            "created_at": created_at.isoformat(),
        }

    def export_all(self, limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        statement = (
            select(memories_table)
            .order_by(memories_table.c.id.asc())
            .limit(limit)
            .offset(offset)
        )
        with self.engine.connect() as connection:
            rows = connection.execute(statement).mappings().all()
        return [
            {**dict(row), "created_at": row["created_at"].isoformat()}
            for row in rows
        ]

    def delete(self, memory_id: int) -> bool:
        from sqlalchemy import delete

        with self.engine.begin() as connection:
            result = connection.execute(
                delete(memories_table).where(memories_table.c.id == memory_id)
            )
        return result.rowcount == 1

    def search(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        statement = select(memories_table).order_by(memories_table.c.id.desc()).limit(limit)
        if query:
            statement = statement.where(memories_table.c.content.ilike(f"%{query}%"))
        with self.engine.connect() as connection:
            rows = connection.execute(statement).mappings().all()
        return [
            {
                **dict(row),
                "created_at": row["created_at"].isoformat(),
            }
            for row in rows
        ]
