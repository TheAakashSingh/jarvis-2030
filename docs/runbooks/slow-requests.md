# Runbook: slow requests (JarvisSlowRequests)

1. Which route? Compare `jarvis_http_request_duration_seconds_bucket` per `route`.
2. Voice and chat routes are legitimately slow (model inference); check whether only they moved.
3. Check CPU, memory and disk I/O; large audit logs make `/metrics` and `/v1/audit/verify` slower (the chain check is cached for 60 s).
4. Look for sandbox containers hogging the host (`docker ps`); the emergency stop kills them.
