from jarvis_core.security import ActionProposal, PermissionTier, evaluate_action


def proposal(name: str, tier: PermissionTier) -> ActionProposal:
    return ActionProposal(
        tool_name=name,
        tier=tier,
        target="local-machine",
        rationale="Test policy",
    )


def test_allowlisted_observe_is_allowed() -> None:
    result = evaluate_action(proposal("system.health", PermissionTier.OBSERVE))
    assert result.allowed is True
    assert result.requires_approval is False


def test_unknown_observe_tool_is_denied() -> None:
    result = evaluate_action(proposal("shell.exec", PermissionTier.OBSERVE))
    assert result.allowed is False


def test_privileged_is_denied() -> None:
    result = evaluate_action(proposal("service.restart", PermissionTier.PRIVILEGED))
    assert result.allowed is False
    assert result.requires_approval is True
