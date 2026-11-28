from jarvis_core.capabilities import build_core_registry
from jarvis_core.langgraph_adapter import build_supervisor_graph
from jarvis_core.memory import SQLiteMemoryStore


def test_supervisor_executes_allowlisted_tool_through_registry(tmp_path):
    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "memory.db")))
    graph = build_supervisor_graph(registry)
    result = graph.invoke({"tool_name": "system.health", "arguments": {}})
    assert result["status"] == "completed"
    assert result["result"]["policy"]["allowed"] is True


def test_supervisor_refuses_unregistered_tool(tmp_path):
    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "memory.db")))
    graph = build_supervisor_graph(registry)
    result = graph.invoke({"tool_name": "shell.exec", "arguments": {"command": "whoami"}})
    assert result["status"] == "failed"
    assert "Unknown tool" in result["error"]
