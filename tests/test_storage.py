from sqlalchemy import create_engine

from jarvis_core.memory import MemoryCreate
from jarvis_core.storage import SQLAlchemyMemoryStore, memory_metadata, normalize_database_url


def test_sqlalchemy_memory_store_persists_and_searches(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'memory.db'}"
    engine = create_engine(database_url, connect_args={"check_same_thread": False})
    memory_metadata.create_all(engine)
    store = SQLAlchemyMemoryStore(database_url, engine=engine)

    saved = store.add(
        MemoryCreate(
            content="Use provenance-aware memory",
            kind="semantic",
            source="test-suite",
            confidence=0.95,
            retention="long_term",
        )
    )
    results = store.search("provenance")

    assert saved["id"] == 1
    assert len(results) == 1
    assert results[0]["kind"] == "semantic"
    assert results[0]["source"] == "test-suite"
    assert results[0]["created_at"]


def test_sqlalchemy_memory_search_empty_query_returns_latest(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'memory.db'}"
    engine = create_engine(database_url)
    memory_metadata.create_all(engine)
    store = SQLAlchemyMemoryStore(database_url, engine=engine)
    store.add(MemoryCreate(content="first"))
    store.add(MemoryCreate(content="second"))

    assert [item["content"] for item in store.search()] == ["second", "first"]


def test_postgres_url_uses_psycopg_three():
    assert normalize_database_url("postgresql://user:pass@db/jarvis") == (
        "postgresql+psycopg://user:pass@db/jarvis"
    )


def test_sqlalchemy_memory_export_and_delete(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'memory.db'}"
    engine = create_engine(database_url)
    memory_metadata.create_all(engine)
    store = SQLAlchemyMemoryStore(database_url, engine=engine)
    first = store.add(MemoryCreate(content="first"))
    second = store.add(MemoryCreate(content="second"))

    assert [item["content"] for item in store.export_all(limit=1, offset=1)] == ["second"]
    assert store.delete(first["id"]) is True
    assert store.delete(first["id"]) is False
    assert [item["id"] for item in store.export_all()] == [second["id"]]
