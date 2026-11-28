import sqlite3

from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import build_core_registry
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.schemas import TaskRecord


def test_audit_chain_verifies_and_detects_tampering(tmp_path):
    database = str(tmp_path / "audit.db")
    log = AuditLog(database)
    log.append("test.started", "test", "case-1", {"safe": True})
    log.append("test.finished", "test", "case-1")

    assert log.verify()["valid"] is True
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE audit_events SET subject = ? WHERE sequence = 1",
            ("tampered",),
        )
    assert log.verify()["valid"] is False


def test_task_lifecycle_writes_audit_events(tmp_path):
    audit = AuditLog(str(tmp_path / "audit.db"))
    tasks = TaskOrchestrator(str(tmp_path / "tasks.db"), audit)
    task = tasks.accept(TaskRecord(goal="Audit this task"))
    tasks.cancel(task.id)

    assert audit.verify()["valid"] is True
    assert audit.verify()["events_checked"] == 2


def test_tool_invocations_are_audited_without_raw_arguments(tmp_path):
    audit = AuditLog(str(tmp_path / "audit.db"))
    memory = SQLiteMemoryStore(str(tmp_path / "memory.db"))
    registry = build_core_registry(memory, audit)
    registry.invoke("system.health")

    assert audit.verify()["valid"] is True
    with sqlite3.connect(str(tmp_path / "audit.db")) as connection:
        details = connection.execute(
            "SELECT details_json FROM audit_events"
        ).fetchone()[0]
    assert "arguments_sha256" in details
    assert "secret" not in details
