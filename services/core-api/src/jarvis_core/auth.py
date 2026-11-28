"""Mandatory bearer authentication, principals and abuse throttling.

Design (see docs/adr/0002-mandatory-authentication-and-principals.md):

* Every route is protected by default through an app-level dependency; only paths
  listed in ``PUBLIC_ROUTE_PATHS`` are exempt, so a forgotten decorator fails closed.
* ``JARVIS_API_TOKEN`` identifies ``JARVIS_API_PRINCIPAL``; ``JARVIS_ADMIN_TOKEN``
  identifies ``JARVIS_ADMIN_PRINCIPAL``. The admin token is also accepted on general
  routes, but admin routes (approvals, emergency stop, workers) reject the API token.
* Tokens are compared as bytes in constant time, so non-ASCII input cannot raise.
* Failed authentications are throttled per client address and every request is
  throttled per principal; both emit audit events.
"""
import hmac
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, NoReturn

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from jarvis_core.audit import AuditLog
from jarvis_core.config import settings
from jarvis_core.ratelimit import SlidingWindowLimiter

PUBLIC_ROUTE_PATHS = frozenset({"/health"})
ANONYMOUS = "anonymous"

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Caller:
    principal: str
    is_admin: bool


@dataclass
class _Limiters:
    requests: SlidingWindowLimiter
    failures: SlidingWindowLimiter


@lru_cache(maxsize=1)
def _limiters() -> _Limiters:
    return _Limiters(
        requests=SlidingWindowLimiter(
            settings.rate_limit_requests, settings.rate_limit_window_seconds
        ),
        failures=SlidingWindowLimiter(
            settings.auth_failure_limit, settings.auth_failure_window_seconds
        ),
    )


def reset_limiters() -> None:
    """Rebuild limiter state from current settings (used by tests)."""
    _limiters.cache_clear()


@lru_cache(maxsize=4)
def _audit_log(path: str) -> AuditLog:
    return AuditLog(path)


def _audit(event_type: str, actor: str, subject: str, details: dict[str, object]) -> None:
    _audit_log(settings.audit_db_path).append(event_type, actor, subject, details)


def _matches(supplied: str, expected: str | None) -> bool:
    if not expected:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _is_public(request: Request) -> bool:
    route = request.scope.get("route")
    return getattr(route, "path", None) in PUBLIC_ROUTE_PATHS


def _reject_throttled(retry_after: int, detail: str) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=detail,
        headers={"Retry-After": str(retry_after)},
    )


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def require_caller(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> Caller:
    """Authenticate the request and expose the caller; applied to every route."""
    if _is_public(request):
        return Caller(ANONYMOUS, False)
    if not settings.api_token:
        # Defence in depth: the lifespan check normally prevents reaching this point.
        raise HTTPException(
            status_code=503, detail="API is not configured: set JARVIS_API_TOKEN"
        )

    limiters = _limiters()
    client = _client_address(request)
    blocked = limiters.failures.peek(client)
    if not blocked.allowed:
        if blocked.first_rejection:
            _audit(
                "auth.throttled",
                ANONYMOUS,
                client,
                {"limit": settings.auth_failure_limit},
            )
        raise _reject_throttled(blocked.retry_after_seconds, "Too many failed authentications")

    caller = _caller_from_credentials(credentials)
    if caller is None:
        _fail_authentication(request, limiters, client, credentials is not None)

    decision = limiters.requests.hit(caller.principal)
    if not decision.allowed:
        if decision.first_rejection:
            _audit(
                "rate_limit.exceeded",
                caller.principal,
                request.url.path,
                {"limit": settings.rate_limit_requests, "method": request.method},
            )
        raise _reject_throttled(decision.retry_after_seconds, "Rate limit exceeded")

    request.state.principal = caller.principal
    return caller


def _caller_from_credentials(credentials: HTTPAuthorizationCredentials | None) -> Caller | None:
    """Resolve a bearer token to a caller, or None when it matches neither token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        return None
    supplied = credentials.credentials
    if _matches(supplied, settings.admin_token):
        return Caller(settings.admin_principal, True)
    if _matches(supplied, settings.api_token):
        return Caller(settings.api_principal, False)
    return None


def _fail_authentication(
    request: Request, limiters: "_Limiters", client: str, supplied_credentials: bool
) -> NoReturn:
    failure = limiters.failures.hit(client)
    if failure.allowed:
        _audit(
            "auth.failed",
            ANONYMOUS,
            client,
            {"method": request.method, "path": request.url.path},
        )
        raise _unauthorized(
            "Invalid bearer token" if supplied_credentials else "Bearer authentication required"
        )
    if failure.first_rejection:
        _audit("auth.throttled", ANONYMOUS, client, {"limit": settings.auth_failure_limit})
    raise _reject_throttled(failure.retry_after_seconds, "Too many failed authentications")


def require_api_token(caller: Annotated[Caller, Depends(require_caller)]) -> str:
    """Return the authenticated principal for any authenticated route."""
    return caller.principal


def require_admin_token(caller: Annotated[Caller, Depends(require_caller)]) -> str:
    """Return the authenticated principal, requiring the separate admin credential."""
    if not settings.admin_token:
        raise HTTPException(
            status_code=503,
            detail="Admin API is disabled: configure JARVIS_ADMIN_TOKEN",
        )
    if not caller.is_admin:
        raise HTTPException(status_code=403, detail="Admin credential required")
    return caller.principal
