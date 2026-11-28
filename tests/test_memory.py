from pathlib import Path

from jarvis_core.memory import MemoryCreate, SQLiteMemoryStore


def test_memory_persists_and_searches(tmp_path: Path) -> None:
    store = SQLiteMemoryStore(str(tmp_path / "memory.db"))
    saved = store.add(MemoryCreate(
        content="User prefers local-first processing",
        kind="preference",
        source="user",
        confidence=1.0,
    ))
    results = store.search("local-first")
    assert saved["id"] == 1
    assert len(results) == 1
    assert results[0]["kind"] == "preference"
    assert results[0]["source"] == "user"


def test_memory_export_and_delete(tmp_path: Path) -> None:
    store = SQLiteMemoryStore(str(tmp_path / "memory.db"))
    first = store.add(MemoryCreate(content="first memory"))
    second = store.add(MemoryCreate(content="second memory"))

    exported = store.export_all(limit=1, offset=1)
    assert [item["content"] for item in exported] == ["second memory"]
    assert store.delete(first["id"]) is True
    assert store.delete(first["id"]) is False
    assert [item["id"] for item in store.export_all()] == [second["id"]]
