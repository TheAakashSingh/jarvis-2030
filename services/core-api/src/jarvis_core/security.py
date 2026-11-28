from enum import IntEnum
from typing import Any

from pydantic import BaseModel, Field


class PermissionTier(IntEnum):
    OBSERVE = 0
    OPERATE = 1
    MODIFY = 2
    PRIVILEGED = 3
    CRITICAL = 4


OBSERVE_ALLOWLIST = {
    "system.health",
    "system.metrics",
    "filesystem.list",
    "filesystem.read",
    "memory.search",
}


class ActionProposal(BaseModel):
    tool_name: str = Field(min_length=1, max_length=100)
    tier: PermissionTier
    target: str = Field(min_length=1, max_length=500)
    rationale: str = Field(min_length=1, max_length=1000)
    arguments: dict[str, Any] = Field(default_factory=dict)


class PolicyDecision(BaseModel):
    allowed: bool
    requires_approval: bool
    reason: str


def evaluate_action(action: ActionProposal) -> PolicyDecision:
    """Fail closed. This evaluates policy only; it does not execute the proposed action."""
    if action.tier == PermissionTier.OBSERVE and action.tool_name in OBSERVE_ALLOWLIST:
        return PolicyDecision(
            allowed=True,
            requires_approval=False,
            reason="Allowlisted read-only tool",
        )
    if action.tier == PermissionTier.OBSERVE:
        return PolicyDecision(
            allowed=False,
            requires_approval=True,
            reason="Read-only tool is not allowlisted",
        )
    if action.tier == PermissionTier.OPERATE:
        return PolicyDecision(
            allowed=False,
            requires_approval=True,
            reason="Operate actions require registered tools and scoped approval",
        )
    if action.tier == PermissionTier.MODIFY:
        return PolicyDecision(
            allowed=False,
            requires_approval=True,
            reason="Modification requires an isolated workspace and approval",
        )
    return PolicyDecision(
        allowed=False,
        requires_approval=True,
        reason="Privileged and critical actions are blocked pending approval",
    )
