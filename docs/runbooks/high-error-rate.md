# Runbook: high 5xx rate (JarvisHighErrorRate)

1. In `/metrics`, find the route with the most `status="5xx"` (`jarvis_http_requests_total`).
2. Search logs by the `x-request-id` of a failing response (it is the trace id).
3. Common causes: SQLite on a full or read-only disk, the Ollama backend timing out (chat only), Docker daemon down (sandbox tools fail closed with 5xx).
4. Mitigate: free disk, restart the dependency, or activate the emergency stop if mutating tools are involved.
