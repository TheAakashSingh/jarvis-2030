from datetime import UTC, datetime, timedelta

import pytest

from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.schemas import TaskRecord, TaskRequest, TaskStatus


def test_worker_claim_heartbeat_and_complete(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    queued = queue.accept(TaskRecord(goal="Bounded task"))
    claimed = queue.claim_next("worker-a", lease_seconds=30)

    assert claimed.id == queued.id
    assert claimed.status == TaskStatus.RUNNING
    assert claimed.worker_id == "worker-a"
    progress = queue.heartbeat(queued.id, "worker-a", lease_seconds=30)
    assert progress.steps_completed == 1
    finished = queue.finish(queued.id, "worker-a", succeeded=True)
    assert finished.status == TaskStatus.SUCCEEDED
    assert finished.finished_at is not None
    assert queue.claim_next("worker-b") is None


def test_worker_cannot_heartbeat_or_finish_another_workers_task(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    task = queue.accept(TaskRecord(goal="Ownership test"))
    queue.claim_next("worker-a")

    with pytest.raises(PermissionError):
        queue.heartbeat(task.id, "worker-b")
    with pytest.raises(PermissionError):
        queue.finish(task.id, "worker-b", succeeded=True)


def test_cancel_revokes_running_worker_lease(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    task = queue.accept(TaskRecord(goal="Cancel running"))
    queue.claim_next("worker-a")
    cancelled = queue.cancel(task.id)

    assert cancelled.status == TaskStatus.CANCELLED
    assert cancelled.lease_expires_at is None
    with pytest.raises(PermissionError):
        queue.finish(task.id, "worker-a", succeeded=True)


def test_step_budget_is_enforced(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    task = queue.accept(TaskRecord(goal="Only one step", max_steps=1))
    queue.claim_next("worker-a")
    assert queue.heartbeat(task.id, "worker-a").steps_completed == 1

    with pytest.raises(TimeoutError):
        queue.heartbeat(task.id, "worker-a")
    assert queue.get(task.id).status == TaskStatus.FAILED


def test_deadline_expired_task_is_not_claimed(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    task = queue.accept(TaskRecord(
        goal="Already expired",
        deadline_at=datetime.now(UTC) - timedelta(seconds=1),
    ))

    assert queue.claim_next("worker-a") is None
    assert queue.get(task.id).status == TaskStatus.FAILED


def test_expired_lease_can_be_reclaimed(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    task = queue.accept(TaskRecord(goal="Recover lease"))
    queue.claim_next("worker-a")
    with queue._connect() as connection:
        connection.execute(
            "UPDATE tasks SET lease_expires_at=? WHERE id=?",
            ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), str(task.id)),
        )

    reclaimed = queue.claim_next("worker-b")
    assert reclaimed.worker_id == "worker-b"
    assert reclaimed.status == TaskStatus.RUNNING


def test_expired_lease_cannot_be_extended_by_old_worker(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    task = queue.accept(TaskRecord(goal="Lease expiry"))
    queue.claim_next("worker-a")
    with queue._connect() as connection:
        connection.execute(
            "UPDATE tasks SET lease_expires_at=? WHERE id=?",
            ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), str(task.id)),
        )
    with pytest.raises(PermissionError):
        queue.heartbeat(task.id, "worker-a")


def test_task_budget_metadata_still_persists(tmp_path):
    queue = TaskOrchestrator(str(tmp_path / "tasks.db"))
    deadline = datetime.now(UTC) + timedelta(hours=2)
    task = queue.accept(
        TaskRecord(
            goal="Persist budgets", deadline_at=deadline,
            max_runtime_seconds=900, max_steps=40,
        )
    )
    loaded = queue.get(task.id)
    assert loaded.deadline_at == deadline
    assert loaded.max_runtime_seconds == 900
    assert loaded.max_steps == 40

def test_task_deadline_requires_timezone():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        TaskRequest(goal="Naive deadline", deadline_at=datetime(2030, 1, 1))
