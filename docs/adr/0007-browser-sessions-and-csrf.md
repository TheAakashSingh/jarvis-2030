# ADR 0007: Browser sessions, CSRF and dashboard hardening

Status: accepted

## Decisions

- The dashboard never keeps a bearer token. `POST /v1/session/login` exchanges a valid API or
  admin token for an opaque session id in an `HttpOnly`, `SameSite=Strict` cookie
  (`Secure` when `JARVIS_SESSION_COOKIE_SECURE=true`, which must be set behind TLS). The role of
  the token (API or admin) becomes the role of the session.
- Sessions are in-process only, stored as SHA-256 digests, idle-limited (30 min) and
  absolute-limited (8 h), capped at 50. A restart signs everyone out; nothing is written to disk.
- **CSRF.** Cookie-authenticated requests with an unsafe method must send `X-CSRF-Token`
  (a per-session secret returned by login and `GET /v1/session`) and, when an `Origin` header
  is present, it must match the `Host`. Failures return 403 and emit `csrf.rejected`. Bearer
  requests are not cookie-ambient and are exempt. An explicit `Authorization` header always
  wins over a cookie.
- Login failures use the same per-client throttle as bearer failures. A bare
  `GET /v1/session` probe (the "am I signed in?" check on page load) is answered 401 without
  counting as a failure, otherwise reloading the login page would lock the user out.
- All responses carry a strict CSP (`default-src 'self'`, no inline script/style, no framing),
  `nosniff`, `no-referrer`, COOP/CORP; `/v1/*` responses are `Cache-Control: no-store`.
- The dashboard builds DOM with `textContent` only; a Playwright test proves hostile server
  text is not interpreted as markup.
- Approvals and emergency stop in the UI work only for admin sessions; the API enforces the
  same, so hiding buttons is a convenience, not the control.

## Consequences

- Cross-site WebSocket/SSE fetches rely on SameSite=Strict plus same-origin; if the dashboard
  is ever served from another origin, CORS and the cookie policy must be redesigned.
- In-memory sessions do not survive restarts or span replicas; a shared store is required
  before running multiple instances.
