# Runbook: failed sign-ins (JarvisLoginFailures)

1. `GET /v1/audit?type=auth.login_failed` shows source details; per-source throttling already applies.
2. If the API is exposed beyond loopback, restrict it at the reverse proxy and confirm TLS.
3. If a token may be known to someone else, rotate `JARVIS_API_TOKEN` and `JARVIS_ADMIN_TOKEN`; sessions end on restart.
