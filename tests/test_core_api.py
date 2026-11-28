from auth_helpers import API_HEADERS
from fastapi.testclient import TestClient

from jarvis_core.main import app

client = TestClient(app, headers=API_HEADERS)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_system_reports_policy_gated_execution_mode() -> None:
    response = client.get("/v1/system")
    assert response.status_code == 200
    assert response.json()["execution"] == "policy_gated_read_only_tools"


def test_task_is_persisted_for_planning_without_execution() -> None:
    response = client.post(
        "/v1/tasks",
        json={"goal": "Inspect system health", "constraints": ["read-only"]},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["goal"] == "Inspect system health"
    assert body["constraints"] == ["read-only"]
    assert body["status"] == "planning"
    assert "durable queue" in body["note"]
    task_id = body["id"]
    assert client.get(f"/v1/tasks/{task_id}").json()["id"] == task_id
    assert client.get("/v1/tasks").json()["count"] >= 1


def test_task_cancellation_endpoint() -> None:
    accepted = client.post("/v1/tasks", json={"goal": "Cancel task"}).json()
    cancelled = client.post(f"/v1/tasks/{accepted['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_empty_goal_is_rejected() -> None:
    response = client.post("/v1/tasks", json={"goal": ""})
    assert response.status_code == 422


def test_tool_catalog_and_read_only_invocation() -> None:
    tools = client.get("/v1/tools")
    assert tools.status_code == 200
    assert {item["name"] for item in tools.json()["tools"]} == {
        "system.health", "memory.search", "memory.write", "filesystem.list", "filesystem.read"
    }
    result = client.post("/v1/tools/system.health/invoke", json={"arguments": {}})
    assert result.status_code == 200
    assert result.json()["policy"]["allowed"] is True


def test_unregistered_tool_is_rejected() -> None:
    result = client.post(
        "/v1/tools/shell.exec/invoke",
        json={"arguments": {"command": "whoami"}},
    )
    assert result.status_code == 404


def test_agent_catalog_marks_unwired_workers_disabled() -> None:
    result = client.get("/v1/agents")
    assert result.status_code == 200
    agents = {item["id"]: item for item in result.json()["agents"]}
    assert agents["langgraph"]["status"] == "integrated"
    assert agents["openhands"]["status"] == "source-vendored-worker-disabled"


def test_local_web_dashboard_is_served_when_present() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "JARVIS 2030" in response.text
