"""Fail-closed behaviour: broken approvals, emergency stop and attribution."""
import pytest
from auth_helpers import ADMIN_HEADERS, API_HEADERS
from fastapi.testclient import TestClient

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import ToolRegistry, ToolSpec, build_core_registry
from jarvis_core.langgraph_adapter import build_supervisor_graph
from jarvis_core.main import app
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.security import ActionProposal, PermissionTier

WRITE_ARGUMENTS = {"file": "README.md"}


def _write_action() -> ActionProposal:
    return ActionProposal(
        tool_name="workspace.write",
        tier=PermissionTier.MODIFY,
        target="workspace/project-a",
        rationale="Apply reviewed patch",
        arguments=WRITE_ARGUMENTS,
    )


def _registry(tmp_path, approvals, calls, audit=None) -> ToolRegistry:
    registry = ToolRegistry(
        audit_log=audit,
        approval_store=approvals,
        emergency_stop_path=str(tmp_path / "STOP"),
    )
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
    return registry


class BrokenApprovalStore(ApprovalStore):
    def consume(self, approval_id, action):
        raise RuntimeError("database is locked")


def test_unreadable_approval_store_denies_execution(tmp_path):
    audit = AuditLog(str(tmp_path / "audit.db"))
    healthy = ApprovalStore(str(tmp_path / "approvals.db"))
    record = healthy.issue(_write_action(), approved_by="operator")
    broken = BrokenApprovalStore(str(tmp_path / "approvals.db"))
    calls: list[dict] = []
    registry = _registry(tmp_path, broken, calls, audit)

    with pytest.raises(PermissionError, match="Approval store unavailable"):
        registry.invoke(
            "workspace.write",
            WRITE_ARGUMENTS,
            approval_id=record.id,
            target="workspace/project-a",
            rationale="Apply reviewed patch",
            actor="test-principal",
        )

    assert calls == []
    event = audit.events(event_type="tool.approval_error")[0]
    assert event["actor"] == "test-principal"
    assert event["details"]["error_type"] == "RuntimeError"


def test_emergency_stop_blocks_write_tools_but_not_reads_through_supervisor(tmp_path):
    approvals = ApprovalStore(str(tmp_path / "approvals.db"))
    record = approvals.issue(_write_action(), approved_by="operator")
    calls: list[dict] = []
    registry = _registry(tmp_path, approvals, calls)
    registry.register(
        ToolSpec(
            name="system.health",
            description="Read",
            tier=PermissionTier.OBSERVE,
            read_only=True,
            handler=lambda arguments: {"ok": True},
            input_schema={"type": "object"},
        )
    )
    graph = build_supervisor_graph(registry)
    registry.set_emergency_stop(True, "test-admin")
    try:
        write_state = {
            "tool_name": "workspace.write",
            "arguments": WRITE_ARGUMENTS,
            "actor": "test-principal",
        }
        blocked = graph.invoke(write_state)
        assert blocked["status"] == "blocked"
        assert "emergency stop" in blocked["error"].lower()
        assert calls == []
        # The stop did not burn the approval: it is still usable after release.
        read = graph.invoke({"tool_name": "system.health", "arguments": {}})
        assert read["status"] == "completed"
    finally:
        registry.set_emergency_stop(False, "test-admin")
    result = registry.invoke(
        "workspace.write",
        WRITE_ARGUMENTS,
        approval_id=record.id,
        target="workspace/project-a",
        rationale="Apply reviewed patch",
    )
    assert result["result"] == {"written": True}


def test_supervisor_attributes_denials_to_the_calling_principal(tmp_path):
    audit = AuditLog(str(tmp_path / "audit.db"))
    registry = _registry(tmp_path, ApprovalStore(str(tmp_path / "a.db")), [], audit)
    graph = build_supervisor_graph(registry)
    result = graph.invoke(
        {"tool_name": "workspace.write", "arguments": WRITE_ARGUMENTS, "actor": "alice"}
    )
    assert result["status"] == "blocked"
    assert audit.events(event_type="tool.denied")[0]["actor"] == "alice"


def test_core_registry_without_audit_log_still_enforces_policy(tmp_path):
    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m.db")))
    with pytest.raises(KeyError):
        registry.invoke("shell.exec", {"command": "id"}, actor="alice")


def test_emergency_stop_halts_worker_dispatch_but_not_task_intake():
    api = TestClient(app, headers=API_HEADERS)
    admin = TestClient(app, headers=ADMIN_HEADERS)
    queued = api.post("/v1/tasks", json={"goal": "Queued before the stop"}).json()
    assert admin.post("/v1/emergency-stop").status_code == 200
    try:
        # Intake and cancellation stay available: tasks are inert records.
        during = api.post("/v1/tasks", json={"goal": "Accepted while stopped"})
        assert during.status_code == 202
        # No worker may obtain a lease while stopped.
        claim = admin.post("/v1/worker/claim", json={"worker_id": "worker-estop"})
        assert claim.status_code == 200
        assert claim.json() is None
        assert api.post(f"/v1/tasks/{during.json()['id']}/cancel").status_code == 200
    finally:
        assert admin.delete("/v1/emergency-stop").status_code == 200
    assert api.get(f"/v1/tasks/{queued['id']}").json()["status"] in {"planning", "accepted"}
