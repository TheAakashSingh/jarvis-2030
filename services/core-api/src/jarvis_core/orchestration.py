from uuid import UUID

from jarvis_core.schemas import TaskRecord, TaskStatus


class TaskOrchestrator:
    """Initial deterministic lifecycle manager; it does not execute tools or claim completion."""

    def accept(self, task: TaskRecord) -> TaskRecord:
        task.status = TaskStatus.PLANNING
        task.note = (
            "Task recorded for planning. No external agent or tool has been invoked. "
            "Execution remains disabled until policy, persistence and verification are wired."
        )
        return task

    def get(self, task_id: UUID) -> TaskRecord | None:
        return None
