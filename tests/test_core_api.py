from fastapi.testclient import TestClient

from jarvis_core.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_system_reports_read_only_execution_mode() -> None:
    response = client.get("/v1/system")
    assert response.status_code == 200
    assert response.json()["execution"] == "read_only_tools_only"


def test_task_is_accepted_for_planning_without_execution() -> None:
    response = client.post("/v1/tasks", json={"goal": "Inspect system health"})
    assert response.status_code == 202
    body = response.json()
    assert body["goal"] == "Inspect system health"
    assert body["status"] == "planning"
    assert "Execution remains disabled" in body["note"]


def test_empty_goal_is_rejected() -> None:
    response = client.post("/v1/tasks", json={"goal": ""})
    assert response.status_code == 422
