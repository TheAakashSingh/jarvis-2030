"""Browser sessions: HttpOnly cookie, CSRF, throttling and security headers."""
import pytest
from auth_helpers import ADMIN_PRINCIPAL, ADMIN_TOKEN, API_PRINCIPAL, API_TOKEN
from fastapi.testclient import TestClient

from jarvis_core import auth, main
from jarvis_core.main import app
from jarvis_core.sessions import CSRF_HEADER, SESSION_COOKIE


def browser() -> TestClient:
    """A client with a cookie jar and no Authorization header, like a real browser."""
    return TestClient(app, base_url="http://testserver")


def login(client: TestClient, token: str = API_TOKEN):
    return client.post("/v1/session/login", json={"token": token})


def test_login_sets_an_httponly_samesite_cookie_and_returns_a_csrf_token():
    client = browser()
    response = login(client)
    assert response.status_code == 200
    body = response.json()
    assert body["principal"] == API_PRINCIPAL and body["is_admin"] is False
    assert len(body["csrf_token"]) >= 32
    cookie = response.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE}=" in cookie
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert API_TOKEN not in response.text and API_TOKEN not in cookie
    assert main.audit_log.events(limit=3, event_type="session.created", newest_first=True)


def test_cookie_authenticates_reads_but_writes_need_a_matching_csrf_token():
    client = browser()
    csrf = login(client).json()["csrf_token"]
    assert client.get("/v1/tools").status_code == 200
    assert client.get("/v1/session").json()["csrf_token"] == csrf

    write = {"content": "csrf protected note"}
    assert client.post("/v1/memory", json=write).status_code == 403
    assert client.post("/v1/memory", json=write, headers={CSRF_HEADER: "wrong"}).status_code == 403
    assert client.post(
        "/v1/memory", json=write, headers={CSRF_HEADER: csrf, "Origin": "http://evil.example"}
    ).status_code == 403
    ok = client.post(
        "/v1/memory", json=write, headers={CSRF_HEADER: csrf, "Origin": "http://testserver"}
    )
    assert ok.status_code == 201 and ok.json()["provenance"]["actor"] == API_PRINCIPAL
    assert main.audit_log.events(limit=5, event_type="csrf.rejected", newest_first=True)


def test_admin_session_can_use_admin_routes_and_api_session_cannot():
    api_client, admin_client = browser(), browser()
    api_csrf = login(api_client).json()["csrf_token"]
    admin_session = login(admin_client, ADMIN_TOKEN).json()
    assert admin_session["principal"] == ADMIN_PRINCIPAL and admin_session["is_admin"] is True
    assert api_client.get("/v1/emergency-stop").status_code == 403
    assert api_client.post(
        "/v1/memory/purge", headers={CSRF_HEADER: api_csrf}
    ).status_code == 403
    assert admin_client.get("/v1/emergency-stop").json()["active"] is False
    assert admin_client.post(
        "/v1/memory/purge", headers={CSRF_HEADER: admin_session["csrf_token"]}
    ).status_code == 200


def test_logout_destroys_the_session_server_side():
    client = browser()
    csrf = login(client).json()["csrf_token"]
    stolen = client.cookies.get(SESSION_COOKIE)
    assert client.post("/v1/session/logout", headers={CSRF_HEADER: csrf}).json() == {
        "logged_out": True
    }
    replay = browser()
    replay.cookies.set(SESSION_COOKIE, stolen)
    assert replay.get("/v1/tools").status_code == 401


def test_bad_login_is_rejected_audited_and_throttled(monkeypatch):
    monkeypatch.setattr(main.settings, "auth_failure_limit", 3)
    auth.reset_limiters()
    client = browser()
    statuses = [client.post("/v1/session/login", json={"token": "x" * 40}).status_code
                for _ in range(5)]
    assert statuses[:3] == [401, 401, 401] and statuses[3:] == [429, 429]
    assert "set-cookie" not in client.post("/v1/session/login", json={"token": "x"}).headers
    # Even a correct token is refused from a throttled client.
    assert login(client).status_code == 429
    assert client.post("/v1/session/login", json={"token": ""}).status_code in (422, 429)


def test_sessions_expire_when_idle(monkeypatch):
    client = browser()
    login(client)
    store = auth.session_store()
    for session in store._sessions.values():
        session.last_seen -= main.settings.session_idle_seconds + 5
    assert client.get("/v1/tools").status_code == 401


def test_bearer_requests_are_unaffected_by_csrf_and_report_no_csrf_token():
    client = TestClient(app, headers={"Authorization": f"Bearer {API_TOKEN}"})
    assert client.post("/v1/memory", json={"content": "bearer write"}).status_code == 201
    assert client.get("/v1/session").json()["csrf_token"] is None
    # A cookie never overrides an explicit (wrong) bearer credential.
    mixed = browser()
    login(mixed)
    assert mixed.get("/v1/tools", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_security_headers_are_present_on_dashboard_and_api():
    client = browser()
    for path in ("/health", "/v1/tools"):
        response = client.get(path, headers={"Authorization": f"Bearer {API_TOKEN}"})
        assert "default-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
    assert client.get("/v1/tools", headers={"Authorization": f"Bearer {API_TOKEN}"}
                      ).headers["cache-control"] == "no-store"
    page = client.get("/")
    assert page.status_code == 200 and "content-security-policy" in page.headers


@pytest.mark.parametrize("path", ["/v1/audit/events", "/v1/workers", "/v1/settings", "/v1/session"])
def test_new_screens_require_authentication(path):
    assert browser().get(path).status_code == 401


def test_audit_events_workers_and_settings_screens_return_safe_data():
    client = TestClient(app, headers={"Authorization": f"Bearer {API_TOKEN}"})
    events = client.get("/v1/audit/events", params={"limit": 5}).json()
    assert 1 <= events["count"] <= 5
    sequences = [e["sequence"] for e in events["items"]]
    assert sequences == sorted(sequences, reverse=True)
    filtered = client.get("/v1/audit/events", params={"event_type": "session.created"}).json()
    assert all(e["event_type"] == "session.created" for e in filtered["items"])
    workers = client.get("/v1/workers").json()
    assert {"embedded", "leased", "emergency_stop"} <= set(workers)
    settings_view = client.get("/v1/settings").json()
    assert API_TOKEN not in str(settings_view) and ADMIN_TOKEN not in str(settings_view)
    assert settings_view["memory"]["encryption_configured"] in (True, False)


def test_unauthenticated_session_probes_never_throttle_a_later_login(monkeypatch):
    monkeypatch.setattr(main.settings, "auth_failure_limit", 3)
    auth.reset_limiters()
    client = browser()
    assert [client.get("/v1/session").status_code for _ in range(8)] == [401] * 8
    assert login(client).status_code == 200
    assert client.get("/v1/session").status_code == 200
    # Probing with a bad credential is still an authentication failure.
    assert [client.get("/v1/session", headers={"Authorization": "Bearer bad"}).status_code
            for _ in range(4)] == [401, 401, 401, 429]
