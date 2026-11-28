"""Failure injection: when a dependency breaks, JARVIS must fail closed and recover cleanly."""
import sqlite3
import threading
import time
from dataclasses import replace

import pytest
from auth_helpers import ADMIN_HEADERS, API_HEADERS
from fastapi.testclient import TestClient
from test_desktop import FakeBackend

from jarvis_core import main
from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.backup import create_backup, verify_backup
from jarvis_core.capabilities import ToolSpec, build_core_registry
from jarvis_core.desktop import DesktopController
from jarvis_core.drill import _settings
from jarvis_core.evidence import EvidenceStore
from jarvis_core.main import app
from jarvis_core.memory import MemoryCipher, SQLiteMemoryStore
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.schemas import TaskRecord
from jarvis_core.security import ActionProposal, PermissionTier

crashing = TestClient(app, headers=API_HEADERS, raise_server_exceptions=False)
admin = TestClient(app, headers=ADMIN_HEADERS, raise_server_exceptions=False)


def registry_with_side_effect(tmp_path, audit):
    approvals = ApprovalStore(str(tmp_path / "approvals.db"))
    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m.db")), audit, approvals,
                                   str(tmp_path / "STOP"))
    effects = []
    registry.register(ToolSpec(
        name="test.write", description="d", tier=PermissionTier.PRIVILEGED, read_only=False,
        handler=lambda arguments: effects.append(arguments) or {"done": True},
        input_schema={"type": "object", "properties": {}, "additionalProperties": False}))
    action = ActionProposal(tool_name="test.write", tier=PermissionTier.PRIVILEGED,
                            target="jarvis-local-runtime",
                            rationale="Invocation requested through the JARVIS capability registry",
                            arguments={})
    return registry, effects, approvals.issue(action, "admin").id


def test_if_the_audit_log_cannot_record_an_approval_the_action_does_not_run(tmp_path, monkeypatch):
    audit = AuditLog(str(tmp_path / "audit.db"))
    registry, effects, approval = registry_with_side_effect(tmp_path, audit)

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(audit, "append", broken)
    with pytest.raises(sqlite3.OperationalError):
        registry.invoke("test.write", {}, approval)
    assert effects == []  # unaudited side effects never happen


def test_a_failed_handler_is_audited_and_does_not_leave_the_approval_reusable(tmp_path):
    audit = AuditLog(str(tmp_path / "audit.db"))
    registry, _, approval = registry_with_side_effect(tmp_path, audit)
    registry._tools["test.write"] = replace(registry._tools["test.write"],
                                            handler=lambda arguments: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        registry.invoke("test.write", {}, approval)
    types = [e["event_type"] for e in audit.events(limit=50)]
    assert "tool.failed" in types
    with pytest.raises(PermissionError):  # consumed: a retry needs a fresh approval
        registry.invoke("test.write", {}, approval)


def test_internal_errors_return_a_generic_500_without_leaking_details(monkeypatch):
    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked: /secret/path/tasks.db")

    monkeypatch.setattr(main.orchestrator, "accept", boom)
    reply = crashing.post("/v1/tasks", json={"goal": "anything at all"})
    assert reply.status_code == 500
    assert "secret" not in reply.text and "locked" not in reply.text
    assert crashing.get("/health").status_code == 200  # the process keeps serving


def test_the_task_database_recovers_after_a_lock_is_released(tmp_path):
    path = tmp_path / "tasks.db"
    orchestrator = TaskOrchestrator(str(path))
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    original = sqlite3.connect

    def impatient(*args, **kwargs):
        kwargs["timeout"] = 0.2
        return original(*args, **kwargs)

    sqlite3.connect = impatient
    try:
        started = time.monotonic()
        with pytest.raises(sqlite3.OperationalError):
            orchestrator.accept(TaskRecord(goal="while locked"), actor="t")
        assert time.monotonic() - started < 5
    finally:
        sqlite3.connect = original
        holder.rollback()
        holder.close()
    assert orchestrator.accept(TaskRecord(goal="after unlock"), actor="t").goal == "after unlock"


def test_a_corrupt_database_stops_startup_instead_of_being_silently_replaced(tmp_path):
    path = tmp_path / "tasks.db"
    TaskOrchestrator(str(path)).accept(TaskRecord(goal="precious"), actor="t")
    path.write_bytes(b"this is not a sqlite database" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        TaskOrchestrator(str(path)).list()
    assert path.read_bytes().startswith(b"this is not")  # the evidence of the damage is kept


def test_a_failed_evidence_write_leaves_no_unsealed_directory(tmp_path):
    store = EvidenceStore(tmp_path / "evidence")
    controller = DesktopController(FakeBackend(), None, store)
    controller.grant("admin", ["screen"], 60, "test")

    def full_disk(evidence_id, metadata):
        raise OSError(28, "No space left on device")

    store.seal = full_disk
    with pytest.raises(OSError):
        controller.screenshot()
    assert list((tmp_path / "evidence").iterdir()) == []


def test_a_backup_taken_during_heavy_writes_is_consistent(tmp_path):
    root = tmp_path / "live"
    root.mkdir()
    settings = _settings(root, MemoryCipher.generate_key())
    audit = AuditLog(settings.audit_db_path)
    audit.append("seed", "t", "s", {})
    stop = threading.Event()
    errors: list[Exception] = []

    def writer():
        counter = 0
        while not stop.is_set():
            try:
                audit.append("load", "writer", f"s{counter}", {"n": counter})
                counter += 1
            except Exception as exc:  # pragma: no cover - would fail the test below
                errors.append(exc)
                return

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        archives = [create_backup(settings, tmp_path / "b") for _ in range(3)]
    finally:
        stop.set()
        thread.join()
    assert not errors
    for archive in archives:
        report = verify_backup(archive)
        assert report["ok"], report  # the audit chain is intact in every snapshot


def test_emergency_stop_still_works_when_the_audit_log_is_failing(tmp_path, monkeypatch):
    """A broken audit store must never be able to prevent the kill switch."""
    audit = AuditLog(str(tmp_path / "audit.db"))
    registry, effects, approval = registry_with_side_effect(tmp_path, audit)
    monkeypatch.setattr(audit, "append",
                        lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("io")))
    try:
        registry.set_emergency_stop(True, "admin", "audit is down")
    except sqlite3.OperationalError:
        pass
    assert registry.emergency_stopped is True
    with pytest.raises((PermissionError, sqlite3.OperationalError)):
        registry.invoke("test.write", {}, approval)
    assert effects == []
