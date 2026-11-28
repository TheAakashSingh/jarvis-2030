from fastapi.testclient import TestClient

from jarvis_core import approval_api
from jarvis_core.main import app
from jarvis_core.security import ActionProposal, PermissionTier

client = TestClient(app)


def action_payload(target: str = "workspace/project-a") -> dict[str, object]:
    return {
        "tool_name": "filesystem.write",
        "tier": int(PermissionTier.MODIFY),
        "target": target,
        "rationale": "Apply an explicitly reviewed patch",
    }


def test_approval_api_requires_configured_token(monkeypatch):
    monkeypatch.delenv("JARVIS_ADMIN_TOKEN", raising=False)
    response = client.post("/v1/approvals", json={"action": action_payload()})
    assert response.status_code == 503


def test_approval_issue_and_consume_are_authenticated_and_one_time(tmp_path, monkeypatch):
    from jarvis_core.approvals import ApprovalStore

    monkeypatch.setenv("JARVIS_ADMIN_TOKEN", "test-secret-token")
    monkeypatch.setenv("JARVIS_ADMIN_PRINCIPAL", "test-operator")
    monkeypatch.setattr(approval_api, "_store", ApprovalStore(str(tmp_path / "approvals.db")))
    headers = {"Authorization": "Bearer test-secret-token"}

    denied = client.post("/v1/approvals", json={"action": action_payload()})
    assert denied.status_code == 401

    issued = client.post(
        "/v1/approvals",
        headers=headers,
        json={"action": action_payload(), "ttl_seconds": 120},
    )
    assert issued.status_code == 201
    record = issued.json()
    assert record["approved_by"] == "test-operator"

    mismatch = client.post(
        f"/v1/approvals/{record['id']}/consume",
        headers=headers,
        json={"action": action_payload("workspace/other")},
    )
    assert mismatch.status_code == 409

    consumed = client.post(
        f"/v1/approvals/{record['id']}/consume",
        headers=headers,
        json={"action": action_payload()},
    )
    assert consumed.status_code == 200
    assert consumed.json()["consumed"] is True
    assert consumed.json()["approved_by"] == "test-operator"

    replay = client.post(
        f"/v1/approvals/{record['id']}/consume",
        headers=headers,
        json={"action": action_payload()},
    )
    assert replay.status_code == 409


def test_approval_action_schema_is_strict():
    action = ActionProposal(**action_payload())
    assert action.tool_name == "filesystem.write"
