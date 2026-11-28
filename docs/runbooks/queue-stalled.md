# Runbook: task queue stalled (JarvisTaskQueueStalled)

1. Is a worker running? `jarvis_local_worker_running` and `GET /v1/workers`; remote workers show `lost`/`revoked`.
2. Emergency stop active? Claims are refused while it is.
3. Region-pinned tasks (`region:<name>`) wait for a worker in that region.
4. Start the embedded worker (`JARVIS_LOCAL_WORKER_ENABLED=true`) or fix the remote worker, then watch the oldest-age gauge fall.
