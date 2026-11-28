from uuid import uuid4

from jarvis_core.orchestration import TaskOrchestrator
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
