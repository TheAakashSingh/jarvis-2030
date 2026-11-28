"""Authenticated approval API for exact, one-time sensitive-action approvals."""
import hmac
import os
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.config import settings
from jarvis_core.security import ActionProposal

router = APIRouter(prefix="/v1/approvals", tags=["security"])
_bearer = HTTPBearer(auto_error=False)
_store = ApprovalStore(settings.approval_db_path)
_audit = AuditLog(settings.audit_db_path)


class ApprovalIssueRequest(BaseModel):
    action: ActionProposal
    ttl_seconds: int = Field(default=300, ge=1, le=3600)


class ApprovalConsumeRequest(BaseModel):
    action: ActionProposal


def _principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> str:
    expected = os.getenv("JARVIS_ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Approval API is disabled: configure JARVIS_ADMIN_TOKEN",
        )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Bearer authentication required")
    if not hmac.compare_digest(credentials.credentials, expected):
        raise HTTPException(status_code=401, detail="Invalid bearer token")
    return os.getenv("JARVIS_ADMIN_PRINCIPAL", "local-admin")


@router.post("", status_code=201)
def issue_approval(
    request: ApprovalIssueRequest,
    principal: Annotated[str, Depends(_principal)],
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


@router.post("/{approval_id}/consume")
def consume_approval(
    approval_id: UUID,
    request: ApprovalConsumeRequest,
    principal: str = Depends(_principal),
) -> dict[str, object]:
    consumed = _store.consume(approval_id, request.action)
    _audit.append(
        "approval.consumed" if consumed else "approval.consume_denied",
        principal,
        str(approval_id),
        {"action_digest": _store.digest(request.action)},
    )
    if not consumed:
        raise HTTPException(
            status_code=409,
            detail="Approval is invalid, expired, mismatched, or already consumed",
        )
    record = _store.get(approval_id)
    return {
        "consumed": True,
        "approval_id": str(approval_id),
        "approved_by": record.approved_by if record else principal,
    }
