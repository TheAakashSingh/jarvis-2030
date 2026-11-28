import os
from uuid import uuid4

import pytest

from jarvis_core.memory import MemoryCreate
from jarvis_core.storage import SQLAlchemyMemoryStore

DATABASE_URL = os.getenv("JARVIS_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="PostgreSQL integration URL not configured",
)


def test_live_postgres_memory_create_search_export_delete():
    store = SQLAlchemyMemoryStore(DATABASE_URL)
    marker = f"postgres-integration-{uuid4()}"
    saved = store.add(
        MemoryCreate(
            content=marker,
            kind="semantic",
            source="postgres-ci",
            confidence=1.0,
            retention="short_term",
        )
    )
    try:
        found = store.search(marker, limit=5)
        assert any(item["id"] == saved["id"] for item in found)
        exported = store.export_all(limit=10000, offset=0)
        assert any(item["id"] == saved["id"] for item in exported)
    finally:
        assert store.delete(saved["id"]) is True
    assert store.delete(saved["id"]) is False
