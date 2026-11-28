from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from jarvis_core.orchestration import IdempotencyConflict, TaskOrchestrator
from jarvis_core.schemas import TaskRecord, TaskStatus


def test_task_survives_orchestrator_restart(tmp_path):
    database = str(tmp_path / "tasks.db")
    first = TaskOrchestrator(database)
    accepted = first.accept(
        TaskRecord(goal="Plan a safe task", constraints=["read-only"])
    )

    restarted = TaskOrchestrator(database)
    loaded = restarted.get(accepted.id)

    assert loaded is not None
    assert loaded.goal == accepted.goal
    assert loaded.constraints == ["read-only"]
    assert loaded.status == TaskStatus.PLANNING


def test_task_list_and_cancel_are_persistent(tmp_path):
    database = str(tmp_path / "tasks.db")
    orchestrator = TaskOrchestrator(database)
    task = orchestrator.accept(TaskRecord(goal="Cancel me"))

    cancelled = orchestrator.cancel(task.id)
    assert cancelled is not None
    assert cancelled.status == TaskStatus.CANCELLED
    assert orchestrator.get(task.id).status == TaskStatus.CANCELLED
    assert len(orchestrator.list()) == 1


def test_missing_task_is_not_created_or_cancelled(tmp_path):
    orchestrator = TaskOrchestrator(str(tmp_path / "tasks.db"))
    assert orchestrator.get(uuid4()) is None
    assert orchestrator.cancel(uuid4()) is None


def test_terminal_task_cannot_be_reopened_by_cancel(tmp_path):
    orchestrator = TaskOrchestrator(str(tmp_path / "tasks.db"))
    task = orchestrator.accept(TaskRecord(goal="Terminal task"))
    with orchestrator._connect() as connection:
        connection.execute(
            "UPDATE tasks SET status = ? WHERE id = ?",
            (TaskStatus.SUCCEEDED.value, str(task.id)),
        )

    result = orchestrator.cancel(task.id)
    assert result.status == TaskStatus.SUCCEEDED


def test_idempotency_key_returns_existing_task(tmp_path):
    orchestrator = TaskOrchestrator(str(tmp_path / "tasks.db"))
    request = TaskRecord(goal="Prepare a release", idempotency_key="release-2026-001")
    first = orchestrator.accept(request)
    second = orchestrator.accept(
        TaskRecord(goal="Prepare a release", idempotency_key="release-2026-001")
    )

    assert first.id == second.id
    assert len(orchestrator.list()) == 1


def test_idempotency_key_rejects_different_payload(tmp_path):
    orchestrator = TaskOrchestrator(str(tmp_path / "tasks.db"))
    orchestrator.accept(
        TaskRecord(goal="Prepare release", idempotency_key="release-2026-002")
    )

    with pytest.raises(IdempotencyConflict):
        orchestrator.accept(
            TaskRecord(goal="Delete production", idempotency_key="release-2026-002")
        )


def test_task_execution_budgets_and_deadline_persist(tmp_path):
    orchestrator = TaskOrchestrator(str(tmp_path / "tasks.db"))
    deadline = datetime.now(UTC) + timedelta(hours=2)
    accepted = orchestrator.accept(
        TaskRecord(
            goal="Run bounded task",
            deadline_at=deadline,
            max_runtime_seconds=900,
            max_steps=40,
        )
    )
    loaded = orchestrator.get(accepted.id)

    assert loaded.deadline_at == deadline
    assert loaded.max_runtime_seconds == 900
    assert loaded.max_steps == 40
