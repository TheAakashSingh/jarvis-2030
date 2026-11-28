from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator

from jarvis_core.planning import Plan


class TaskStatus(StrEnum):
    ACCEPTED = "accepted"
    PLANNING = "planning"
    RUNNING = "running"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    AWAITING_APPROVAL = "awaiting_approval"
    READY = "ready"
    EXPIRED = "expired"
    REQUIRES_ATTENTION = "requires_attention"


class TaskRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    constraints: list[str] = Field(default_factory=list, max_length=30)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)
    deadline_at: datetime | None = None
    max_runtime_seconds: int = Field(default=300, ge=1, le=86400)
    max_steps: int = Field(default=20, ge=1, le=1000)
    max_recoveries: int = Field(default=3, ge=0, le=10)
    plan: Plan | None = None

    @field_validator("deadline_at")
    @classmethod
    def deadline_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("deadline_at must include a timezone")
        return value


class TaskRecord(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    goal: str
    constraints: list[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.ACCEPTED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    note: str = "Accepted for planning; no tools have been executed."
    idempotency_key: str | None = None
    deadline_at: datetime | None = None
    max_runtime_seconds: int = 300
    max_steps: int = 20
    worker_id: str | None = None
    lease_expires_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    steps_completed: int = 0
    # Times a crashed/expired worker lease was reclaimed; bounded by max_recoveries.
    recoveries: int = 0
    max_recoveries: int = 3
    # Step awaiting an operator decision while status is awaiting_approval.
    pending_step: str | None = None

    @field_validator("deadline_at")
    @classmethod
    def deadline_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("deadline_at must include a timezone")
        return value


class WorkerClaimRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=128)
    lease_seconds: int = Field(default=30, ge=5, le=300)


class WorkerTaskRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=128)
    lease_seconds: int = Field(default=30, ge=5, le=300)


class WorkerFailureRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=128)
    error_code: str = Field(min_length=1, max_length=80)


class PlanPreviewRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    constraints: list[str] = Field(default_factory=list, max_length=30)


class StepDecisionRequest(BaseModel):
    """Optional operator note recorded with an approve/reject decision."""

    reason: str | None = Field(default=None, min_length=1, max_length=300)


class EmergencyStopRequest(BaseModel):
    """Optional operator justification recorded in the audit trail."""

    reason: str | None = Field(default=None, min_length=1, max_length=200)


class ToolInvokeRequest(BaseModel):
    arguments: dict[str, object] = Field(default_factory=dict)
    approval_id: UUID | None = None
    target: str = Field(default="jarvis-local-runtime", min_length=1, max_length=500)
    rationale: str = Field(
        default="Invocation requested through the JARVIS capability registry",
        min_length=1,
        max_length=1000,
    )


class SupervisorExecutionRequest(BaseModel):
    tool_name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, object] = Field(default_factory=dict)
