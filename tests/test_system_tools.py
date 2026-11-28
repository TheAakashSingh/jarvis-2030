from fastapi.testclient import TestClient

from jarvis_core.main import app

client = TestClient(app)


def test_system_tool_is_registered() -> None:
    response = client.get("/v1/tools")
    assert response.status_code == 200
    assert response.json()["tools"][0]["name"] == "system.health"


def test_system_health_returns_read_only_metrics() -> None:
    response = client.get("/v1/tools/system.health")
    assert response.status_code == 200
    body = response.json()
    assert "cpu_percent" in body
    assert "memory" in body
    assert "root_disk" in body
