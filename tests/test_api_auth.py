from fastapi.testclient import TestClient
from pydantic import ValidationError

from jarvis_core.config import Settings, settings
from jarvis_core.main import app


def test_general_api_requires_bearer_when_api_token_configured(monkeypatch):
    monkeypatch.setattr(settings, "api_token", "a" * 64)
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.get("/v1/system").status_code == 401
    assert client.get("/v1/system", headers={"Authorization": "Basic abc"}).status_code == 401
    response = client.get("/v1/system", headers={"Authorization": f"Bearer {'a' * 64}"})
    assert response.status_code == 200


def test_non_loopback_binding_requires_api_token():
    try:
        Settings(host="0.0.0.0")
    except ValidationError as exc:
        assert "JARVIS_API_TOKEN is required" in str(exc)
    else:
        raise AssertionError("Non-loopback binding must require an API token")


def test_api_token_must_be_long_enough():
    try:
        Settings(host="0.0.0.0", api_token="too-short")
    except ValidationError as exc:
        assert "at least 32 characters" in str(exc)
    else:
        raise AssertionError("Short API token must be rejected")
