"""Guards the fail-closed default: no route may be reachable without credentials.

Routes are enumerated from the public OpenAPI schema so that nested/included
routers (such as the approval API) cannot be skipped by a framework detail.
"""
import re

import pytest
from auth_helpers import API_HEADERS
from fastapi.testclient import TestClient
from starlette.routing import Mount

from jarvis_core.auth import PUBLIC_ROUTE_PATHS
from jarvis_core.main import app

client = TestClient(app)

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
DOC_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
EXPECTED_ADMIN_ROUTES = {
    ("GET", "/v1/emergency-stop"),
    ("POST", "/v1/remote/workers"),
    ("DELETE", "/v1/remote/workers/{worker_id}"),
    ("POST", "/v1/desktop/grants"),
    ("DELETE", "/v1/desktop/grants"),
    ("DELETE", "/v1/desktop/grants/{grant_id}"),
    ("POST", "/v1/emergency-stop"),
    ("DELETE", "/v1/emergency-stop"),
    ("POST", "/v1/approvals"),
    ("POST", "/v1/worker/claim"),
    ("POST", "/v1/worker/{task_id}/heartbeat"),
    ("POST", "/v1/worker/{task_id}/complete"),
    ("POST", "/v1/worker/{task_id}/fail"),
    ("POST", "/v1/tasks/{task_id}/steps/{step_id}/approve"),
    ("POST", "/v1/tasks/{task_id}/steps/{step_id}/reject"),
    ("POST", "/v1/tasks/{task_id}/requeue"),
    ("GET", "/v1/memory/{memory_id}/reveal"),
    ("POST", "/v1/memory/purge"),
}


def _operations() -> list[tuple[str, str]]:
    return sorted(
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        for method in item
        if method in HTTP_METHODS
    )


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def test_the_schema_lists_every_expected_area():
    paths = {path for _, path in _operations()}
    assert len(_operations()) >= 25
    assert {"/v1/approvals", "/v1/tasks", "/v1/memory", "/v1/worker/claim"} <= paths


@pytest.mark.parametrize(
    ("method", "path"),
    [(m, p) for m, p in _operations() if p not in PUBLIC_ROUTE_PATHS],
)
def test_every_non_public_route_requires_authentication(method, path):
    response = client.request(method, _concrete(path))
    assert response.status_code == 401, f"{method} {path} is reachable without credentials"


def test_public_routes_are_exactly_the_documented_set():
    assert PUBLIC_ROUTE_PATHS == {"/health", "/v1/session/login"}
    assert client.get("/health").status_code == 200


def test_admin_only_routes_are_the_expected_set():
    admin = {
        (method, path)
        for method, path in _operations()
        if path not in PUBLIC_ROUTE_PATHS
        and client.request(method, _concrete(path), headers=API_HEADERS).status_code == 403
    }
    assert admin == EXPECTED_ADMIN_ROUTES


def test_non_api_routes_are_only_docs_and_the_static_dashboard():
    from fastapi.routing import APIRoute

    for route in app.routes:
        if isinstance(route, APIRoute) or type(route).__name__ == "_IncludedRouter":
            continue
        if isinstance(route, Mount):
            assert route.path == "" and route.name == "web"
        else:
            assert route.path in DOC_PATHS, f"unexpected unprotected route {route.path}"


def test_a_route_added_without_any_dependency_is_still_protected():
    @app.get("/v1/_coverage_probe")
    async def probe() -> dict[str, bool]:
        return {"reachable": True}

    # The static mount at "/" would shadow a late route, so move the probe to the front.
    route = app.router.routes.pop()
    app.router.routes.insert(0, route)
    try:
        assert client.get("/v1/_coverage_probe").status_code == 401
        assert client.get("/v1/_coverage_probe", headers=API_HEADERS).status_code == 200
    finally:
        app.router.routes.remove(route)
