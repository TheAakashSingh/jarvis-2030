"""Authenticated approval API for exact, one-time sensitive-action approvals."""
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.auth import require_admin_token
from jarvis_core.config import settings
from jarvis_core.security import ActionProposal

router = APIRouter(prefix="/v1/approvals", tags=["security"])
_store = ApprovalStore(settings.approval_db_path)
_audit = AuditLog(settings.audit_db_path)


class ApprovalIssueRequest(BaseModel):
    action: ActionProposal
    ttl_seconds: int = Field(default=300, ge=1, le=3600)


@router.post("", status_code=201)
def issue_approval(
    request: ApprovalIssueRequest,
    principal: Annotated[str, Depends(require_admin_token)],
) -> dict[str, object]:
    record = _store.issue(
        request.action,
        approved_by=principal,
        ttl_seconds=request.ttl_seconds,
    )
    _audit.append(
        "approval.issued",
        principal,
        str(record.id),
        {"action_digest": record.action_digest, "expires_at": record.expires_at.isoformat()},
    )
    return record.model_dump(mode="json")

