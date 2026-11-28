import pytest

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import ToolRegistry, ToolSpec, build_core_registry
from jarvis_core.memory import MemoryCreate, SQLiteMemoryStore
from jarvis_core.security import ActionProposal, PermissionTier


@pytest.fixture
def registry(tmp_path):
    store = SQLiteMemoryStore(str(tmp_path / "memory.db"))
    store.add(MemoryCreate(content="JARVIS integration test memory", source="test"))
    return build_core_registry(store)


def test_registry_lists_only_registered_tools(registry):
    names = {item["name"] for item in registry.describe()}
    assert names == {"system.health", "memory.search", "memory.write"}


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



def test_sensitive_tool_requires_exact_one_time_approval(tmp_path):
    approvals = ApprovalStore(str(tmp_path / "approvals.db"))
    registry = ToolRegistry(approval_store=approvals, emergency_stop_path=str(tmp_path / "STOP"))
    calls = []
    registry.register(
        ToolSpec(
            name="workspace.write",
            description="Test sensitive write",
            tier=PermissionTier.MODIFY,
            read_only=False,
            handler=lambda arguments: calls.append(arguments) or {"written": True},
            input_schema={"type": "object"},
        )
    )
    action = ActionProposal(
        tool_name="workspace.write",
        tier=PermissionTier.MODIFY,
        target="workspace/project-a",
        rationale="Apply reviewed patch",
        arguments={"file": "README.md"},
    )
    with pytest.raises(PermissionError):
        registry.invoke(
            "workspace.write",
            {"file": "README.md"},
            target=action.target,
            rationale=action.rationale,
        )
    record = approvals.issue(action, approved_by="test-operator")
    with pytest.raises(PermissionError):
        registry.invoke(
            "workspace.write",
            {"file": "README.md"},
            approval_id=record.id,
            target="workspace/other",
            rationale=action.rationale,
        )
    with pytest.raises(PermissionError):
        registry.invoke(
            "workspace.write",
            {"file": "another.txt"},
            approval_id=record.id,
            target=action.target,
            rationale=action.rationale,
        )
    result = registry.invoke(
        "workspace.write",
        {"file": "README.md"},
        approval_id=record.id,
        target=action.target,
        rationale=action.rationale,
    )
    assert result["policy"]["allowed"] is True
    assert result["policy"]["requires_approval"] is True
    assert calls == [{"file": "README.md"}]
    with pytest.raises(PermissionError):
        registry.invoke(
            "workspace.write",
            {"file": "README.md"},
            approval_id=record.id,
            target=action.target,
            rationale=action.rationale,
        )


def test_emergency_stop_blocks_sensitive_tools_and_is_audited(tmp_path):
    audit = AuditLog(str(tmp_path / "audit.db"))
    registry = ToolRegistry(
        audit_log=audit,
        emergency_stop_path=str(tmp_path / "STOP"),
    )
    registry.register(
        ToolSpec(
            name="workspace.write",
            description="Test sensitive write",
            tier=PermissionTier.MODIFY,
            read_only=False,
            handler=lambda arguments: {"written": True},
            input_schema={"type": "object"},
        )
    )
    registry.set_emergency_stop(True, "test-operator")
    assert registry.emergency_stopped is True
    with pytest.raises(PermissionError, match="emergency stop"):
        registry.invoke("workspace.write")
    registry.set_emergency_stop(False, "test-operator")
    assert registry.emergency_stopped is False
    assert audit.verify()["valid"] is True
