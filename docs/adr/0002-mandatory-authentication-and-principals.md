# ADR 0002: Authentication is mandatory and attributed to real principals

- Status: Accepted
- Date: 2026-11-28
- Supersedes: the optional-token / loopback-open mode described in earlier docs

## Context
The first control plane accepted unauthenticated requests on loopback and recorded
the placeholder actors `local-loopback` and `jarvis-core` in the audit log. That made
the audit trail non-attributable, left every capability reachable by any local process,
and hid two defects: emergency stop was unusable when the API and admin tokens differed,
and a non-ASCII `Authorization` header caused HTTP 500 through `hmac.compare_digest`.

## Decision
1. **No open mode.** The service refuses to start (`lifespan`) and every protected route
   answers 503 if `JARVIS_API_TOKEN` is unset. Tokens must be at least 32 characters.
2. **Protected by default.** One app-level dependency (`auth.require_api_token`)
   guards every route. The only exemptions are listed in `auth.PUBLIC_ROUTE_PATHS`
   (`/health`). A route added without thinking about auth is therefore authenticated.
   `tests/test_route_coverage.py` enumerates the OpenAPI schema and fails if any
   operation is reachable without credentials or if the admin-only set changes.
3. **Two credentials, two principals.** `JARVIS_API_TOKEN` maps to
   `JARVIS_API_PRINCIPAL`; `JARVIS_ADMIN_TOKEN` (different value, also >= 32 chars)
   maps to `JARVIS_ADMIN_PRINCIPAL`. The admin token is accepted anywhere; admin routes
   (approvals, emergency stop, worker lifecycle) additionally require it and answer
   403 to the API token and 503 when no admin token is configured. Reserved principal
   names (`jarvis-core`, `system`, `anonymous`) cannot be configured.
4. **Attribution.** Request-driven audit events carry the authenticated principal.
   `audit.SYSTEM_ACTOR` is reserved for events the core originates itself.
5. **Abuse controls.** Tokens are compared as UTF-8 bytes in constant time. Failed
   authentications are counted per client address (`auth.failed`, then one
   `auth.throttled` and HTTP 429 with `Retry-After`). Authenticated traffic is limited per
   principal (`rate_limit.exceeded`). Request bodies are capped per path by an ASGI
   middleware that also counts streamed bytes, so chunked uploads cannot bypass the cap.

## Consequences
- Existing clients must send `Authorization: Bearer ...`; the dashboard already prompts.
- Compose refuses to start without both tokens.
- Limits are per process. Running several API replicas needs a shared limiter store.
- A client that is being throttled for failed logins is refused even with valid
  credentials until its window ends. This is intentional for brute-force resistance.
- Static bearer tokens are a stopgap. Phase 4 replaces browser use with an HttpOnly
  session plus CSRF; Phase 8 introduces per-worker identity (mTLS).
