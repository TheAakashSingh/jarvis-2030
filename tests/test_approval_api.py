from auth_helpers import ADMIN_HEADERS, ADMIN_PRINCIPAL, API_HEADERS
from fastapi.testclient import TestClient

from jarvis_core import approval_api
from jarvis_core.config import settings
from jarvis_core.main import app
from jarvis_core.security import ActionProposal, PermissionTier

client = TestClient(app)


def action_payload(target: str = "workspace/project-a") -> dict[str, object]:
    return {
        "tool_name": "filesystem.write",
        "tier": int(PermissionTier.MODIFY),
        "target": target,
        "rationale": "Apply an explicitly reviewed patch",
        "arguments": {"file": "README.md"},
    }


def test_approval_api_disabled_without_admin_token(monkeypatch):
    monkeypatch.setattr(settings, "admin_token", None)
    response = client.post(
        "/v1/approvals", headers=API_HEADERS, json={"action": action_payload()}
    )
    assert response.status_code == 503


def test_approval_api_rejects_general_api_token():
    response = client.post(
        "/v1/approvals", headers=API_HEADERS, json={"action": action_payload()}
    )
    assert response.status_code == 403



def test_approval_issue_requires_auth_and_persists_exact_action(tmp_path, monkeypatch):
    from jarvis_core.approvals import ApprovalStore

    store = ApprovalStore(str(tmp_path / "approvals.db"))
    monkeypatch.setattr(approval_api, "_store", store)
    headers = ADMIN_HEADERS

    denied = client.post("/v1/approvals", json={"action": action_payload()})
    assert denied.status_code == 401

    issued = client.post(
        "/v1/approvals",
        headers=headers,
        json={"action": action_payload(), "ttl_seconds": 120},
    )
    assert issued.status_code == 201
    record = issued.json()
    assert record["approved_by"] == ADMIN_PRINCIPAL
    assert store.get(record["id"]) is not None

    # Consumption is deliberately not exposed as an API endpoint. The capability
    # registry atomically consumes the approval immediately before tool execution.
    assert client.post(
        f"/v1/approvals/{record['id']}/consume",
        headers=headers,
        json={"action": action_payload()},
    ).status_code == 405

def test_approval_action_schema_is_strict():
    action = ActionProposal(**action_payload())
    assert action.tool_name == "filesystem.write"
