from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class TaskStatus(StrEnum):
    ACCEPTED = "accepted"
    PLANNING = "planning"
    RUNNING = "running"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    AWAITING_APPROVAL = "awaiting_approval"


class TaskRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    constraints: list[str] = Field(default_factory=list, max_length=30)


class TaskRecord(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    goal: str
    constraints: list[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.ACCEPTED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    note: str = "Accepted for planning; no tools have been executed."


class ToolInvokeRequest(BaseModel):
    arguments: dict[str, object] = Field(default_factory=dict)


class SupervisorExecutionRequest(BaseModel):
    tool_name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, object] = Field(default_factory=dict)
