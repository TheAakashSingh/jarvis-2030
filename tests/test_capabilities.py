import pytest

from jarvis_core.capabilities import build_core_registry
from jarvis_core.memory import MemoryCreate, SQLiteMemoryStore


@pytest.fixture
def registry(tmp_path):
    store = SQLiteMemoryStore(str(tmp_path / "memory.db"))
    store.add(MemoryCreate(content="JARVIS integration test memory", source="test"))
    return build_core_registry(store)


def test_registry_lists_only_registered_tools(registry):
    names = {item["name"] for item in registry.describe()}
    assert names == {"system.health", "memory.search"}


def test_health_tool_runs_through_policy(registry):
    result = registry.invoke("system.health")
    assert result["tool"] == "system.health"
    assert result["policy"]["allowed"] is True
    assert "memory" in result["result"]


def test_memory_search_is_bounded_and_returns_results(registry):
    result = registry.invoke("memory.search", {"query": "integration", "limit": 5})
    assert len(result["result"]) == 1
    assert result["result"][0]["source"] == "test"


def test_unknown_tools_are_not_dispatched(registry):
    with pytest.raises(KeyError):
        registry.invoke("shell.exec", {"command": "id"})


def test_memory_search_rejects_unexpected_arguments(registry):
    with pytest.raises(ValueError):
        registry.invoke("memory.search", {"query": "x", "path": "/etc/passwd"})
