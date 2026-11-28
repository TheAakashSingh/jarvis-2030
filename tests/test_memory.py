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
