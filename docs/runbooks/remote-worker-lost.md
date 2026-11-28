# Runbook: remote worker lost (JarvisRemoteWorkerLost)

1. `GET /v1/remote/workers` shows state and last seen.
2. Its leases expire on their own and the next claim recovers the tasks; a late result from the old worker is rejected (409).
3. If the host is compromised or the key leaked: `DELETE /v1/remote/workers/{id}` (releases leases at once) and issue a new certificate and signing key.
4. Certificate expired? Reissue with `scripts/dev_pki.py` (or your CA) and re-enroll.
