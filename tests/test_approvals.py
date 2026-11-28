from datetime import UTC, datetime, timedelta

from jarvis_core.approvals import ApprovalStore
from jarvis_core.security import ActionProposal, PermissionTier


def proposal(target: str = "workspace/project-a") -> ActionProposal:
    return ActionProposal(
        tool_name="filesystem.write",
        tier=PermissionTier.MODIFY,
        target=target,
        rationale="Apply an explicitly reviewed patch",
    )


def test_approval_is_bound_to_exact_action_and_one_time(tmp_path):
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    approval = store.issue(proposal(), approved_by="local-user")

    assert store.consume(approval.id, proposal()) is True
    assert store.consume(approval.id, proposal()) is False
    assert store.get(approval.id).consumed_at is not None


def test_approval_cannot_be_reused_for_different_target(tmp_path):
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    approval = store.issue(proposal(), approved_by="local-user")

    assert store.consume(approval.id, proposal("workspace/project-b")) is False
    assert store.consume(approval.id, proposal()) is True


def test_expired_approval_is_rejected(tmp_path):
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    approval = store.issue(proposal(), approved_by="local-user")
    expired = datetime.now(UTC) - timedelta(seconds=1)
    with store._connect() as connection:
        connection.execute(
            "UPDATE approvals SET expires_at = ? WHERE id = ?",
            (expired.isoformat(), str(approval.id)),
        )

    assert store.consume(approval.id, proposal()) is False


def test_issue_requires_principal_and_bounded_ttl(tmp_path):
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    try:
        store.issue(proposal(), approved_by=" ")
        assert False, "blank approver should fail"
    except ValueError:
        pass
    try:
        store.issue(proposal(), approved_by="local-user", ttl_seconds=3601)
        assert False, "oversized TTL should fail"
    except ValueError:
        pass
