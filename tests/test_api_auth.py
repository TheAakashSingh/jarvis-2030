import pytest
from auth_helpers import (
    ADMIN_HEADERS,
    ADMIN_PRINCIPAL,
    API_HEADERS,
    API_PRINCIPAL,
    API_TOKEN,
)
from fastapi.testclient import TestClient
from pydantic import ValidationError

from jarvis_core import auth, main
from jarvis_core.config import Settings, settings
from jarvis_core.main import app

client = TestClient(app)


def last_sequence() -> int:
    return int(main.audit_log.verify()["events_checked"])


def events_since(sequence: int, event_type: str | None = None) -> list[dict]:
    return main.audit_log.events(limit=1000, after_sequence=sequence, event_type=event_type)


def test_health_is_the_only_public_route():
    assert client.get("/health").status_code == 200
    assert client.get("/v1/system").status_code == 401
    assert client.get("/v1/tasks").status_code == 401
    assert client.get("/v1/audit/verify").status_code == 401
    denied = client.get("/v1/system", headers={"Authorization": "Basic abc"})
    assert denied.status_code == 401
    assert denied.headers["www-authenticate"] == "Bearer"
    assert client.get("/v1/system", headers=API_HEADERS).status_code == 200


def test_wrong_token_is_rejected():
    response = client.get("/v1/system", headers={"Authorization": "Bearer " + "x" * 40})
    assert response.status_code == 401


def test_non_ascii_credentials_are_rejected_not_a_server_error():
    response = client.get(
        "/v1/system", headers={"Authorization": "Bearer tökén-ünïcode".encode()}
    )
    assert response.status_code == 401


def test_requests_are_refused_when_no_api_token_is_configured(monkeypatch):
    monkeypatch.setattr(settings, "api_token", None)
    assert client.get("/v1/system", headers=API_HEADERS).status_code == 503
    assert client.get("/health").status_code == 200


def test_startup_is_refused_without_api_token(monkeypatch):
    monkeypatch.setattr(settings, "api_token", None)
    with pytest.raises(RuntimeError, match="JARVIS_API_TOKEN"):
        with TestClient(app):
            pass


def test_admin_token_is_accepted_for_general_routes():
    assert client.get("/v1/system", headers=ADMIN_HEADERS).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/v1/emergency-stop"),
        ("post", "/v1/emergency-stop"),
        ("delete", "/v1/emergency-stop"),
        ("post", "/v1/worker/claim"),
        ("post", "/v1/approvals"),
    ],
)
def test_admin_routes_reject_the_general_api_token(method, path):
    response = client.request(method.upper(), path, headers=API_HEADERS)
    assert response.status_code == 403
    assert client.request(method.upper(), path).status_code == 401


def test_emergency_stop_is_usable_with_distinct_admin_token():
    start = last_sequence()
    try:
        assert client.get("/v1/emergency-stop", headers=ADMIN_HEADERS).json()["active"] is False
        assert client.post("/v1/emergency-stop", headers=ADMIN_HEADERS).json()["active"] is True
    finally:
        released = client.delete("/v1/emergency-stop", headers=ADMIN_HEADERS)
    assert released.json()["active"] is False
    events = events_since(start)
    assert {event["actor"] for event in events if event["event_type"].startswith("emergency")} == {
        ADMIN_PRINCIPAL
    }


def test_emergency_stop_records_who_when_and_why():
    start = last_sequence()
    try:
        activated = client.post(
            "/v1/emergency-stop", headers=ADMIN_HEADERS, json={"reason": "suspicious tool call"}
        )
        assert activated.status_code == 200
    finally:
        client.request(
            "DELETE", "/v1/emergency-stop", headers=ADMIN_HEADERS, json={"reason": "reviewed"}
        )
    events = events_since(start)
    activated_event = next(e for e in events if e["event_type"] == "emergency_stop.activated")
    released_event = next(e for e in events if e["event_type"] == "emergency_stop.released")
    assert activated_event["actor"] == ADMIN_PRINCIPAL
    assert activated_event["details"]["reason"] == "suspicious tool call"
    assert released_event["details"]["reason"] == "reviewed"
    assert activated_event["created_at"]
    too_long = client.post(
        "/v1/emergency-stop", headers=ADMIN_HEADERS, json={"reason": "x" * 201}
    )
    assert too_long.status_code == 422


def test_worker_routes_work_with_admin_token():
    response = client.post(
        "/v1/worker/claim", headers=ADMIN_HEADERS, json={"worker_id": "w-1"}
    )
    assert response.status_code == 200


def test_request_driven_audit_events_carry_the_configured_principal():
    start = last_sequence()
    api = TestClient(app, headers=API_HEADERS)
    assert api.post("/v1/tasks", json={"goal": "Audit attribution"}).status_code == 202
    assert api.post(
        "/v1/memory", json={"kind": "episodic", "content": "attribution", "source": "test"}
    ).status_code == 201
    assert api.post(
        "/v1/tools/system.health/invoke", json={"arguments": {}}
    ).status_code == 200
    assert api.post(
        "/v1/supervisor/execute", json={"tool_name": "system.health", "arguments": {}}
    ).status_code == 200
    assert api.get("/v1/memory/export").status_code == 200

    events = events_since(start)
    by_type = {event["event_type"]: event for event in events}
    for expected in (
        "task.accepted",
        "memory.created",
        "tool.completed",
        "memory.exported",
    ):
        assert by_type[expected]["actor"] == API_PRINCIPAL, expected
    assert all(event["actor"] != "jarvis-core" for event in events)
    assert main.audit_log.verify()["valid"] is True


def test_failed_authentication_is_audited_then_throttled(monkeypatch):
    monkeypatch.setattr(settings, "auth_failure_limit", 3)
    auth.reset_limiters()
    start = last_sequence()
    statuses = [
        client.get("/v1/system", headers={"Authorization": "Bearer " + "z" * 40}).status_code
        for _ in range(5)
    ]
    assert statuses == [401, 401, 401, 429, 429]

    throttled = client.get("/v1/system", headers={"Authorization": "Bearer " + "z" * 40})
    assert throttled.status_code == 429
    assert int(throttled.headers["retry-after"]) >= 1
    # Valid credentials from a throttled client are also refused until the window ends.
    assert client.get("/v1/system", headers=API_HEADERS).status_code == 429

    assert len(events_since(start, "auth.failed")) == 3
    assert len(events_since(start, "auth.throttled")) == 1
    assert "z" * 10 not in str(events_since(start)), "tokens must never be logged"


def test_per_principal_rate_limit_is_enforced_and_audited(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_requests", 3)
    auth.reset_limiters()
    start = last_sequence()
    statuses = [client.get("/v1/system", headers=API_HEADERS).status_code for _ in range(5)]
    assert statuses == [200, 200, 200, 429, 429]
    limited = client.get("/v1/system", headers=API_HEADERS)
    assert int(limited.headers["retry-after"]) >= 1

    # A different principal has its own budget.
    assert client.get("/v1/system", headers=ADMIN_HEADERS).status_code == 200

    events = events_since(start, "rate_limit.exceeded")
    assert len(events) == 1
    assert events[0]["actor"] == API_PRINCIPAL


def test_oversized_json_body_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "max_json_body_bytes", 2_000)
    api = TestClient(app, headers=API_HEADERS)
    ok = api.post("/v1/tasks", json={"goal": "small"})
    assert ok.status_code == 202
    big = api.post("/v1/tasks", json={"goal": "x" * 5_000})
    assert big.status_code == 413


def test_chunked_body_cannot_bypass_the_limit(monkeypatch):
    monkeypatch.setattr(settings, "max_json_body_bytes", 1_000)

    def chunks():
        for _ in range(10):
            yield b'{"goal": "' + b"y" * 400 + b'"}'

    response = TestClient(app, headers=API_HEADERS).post(
        "/v1/tasks", content=chunks(), headers={"content-type": "application/json"}
    )
    assert response.status_code == 413


def test_oversized_audio_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "max_audio_body_bytes", 1_000)
    response = TestClient(app, headers=API_HEADERS).post(
        "/v1/voice/transcribe",
        content=b"\x00" * 5_000,
        headers={"content-type": "audio/wav"},
    )
    assert response.status_code == 413


def test_non_loopback_binding_requires_api_token():
    with pytest.raises(ValidationError, match="JARVIS_API_TOKEN is required"):
        Settings(host="0.0.0.0", api_token=None)


def test_api_token_must_be_long_enough():
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(host="0.0.0.0", api_token="too-short")


def test_admin_token_must_be_long_and_distinct():
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(api_token=API_TOKEN, admin_token="short")
    with pytest.raises(ValidationError, match="must differ"):
        Settings(api_token=API_TOKEN, admin_token=API_TOKEN)


@pytest.mark.parametrize("principal", ["", "has space", "jarvis-core", "Anonymous", "a" * 65])
def test_invalid_or_reserved_principals_are_rejected(principal):
    with pytest.raises(ValidationError, match="PRINCIPAL"):
        Settings(api_token=API_TOKEN, api_principal=principal)


def test_principals_must_be_distinct():
    with pytest.raises(ValidationError, match="must differ"):
        Settings(api_token=API_TOKEN, api_principal="same", admin_principal="same")
