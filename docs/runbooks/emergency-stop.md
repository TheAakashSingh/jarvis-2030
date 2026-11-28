# Runbook: emergency stop active (JarvisEmergencyStopActive)

Expected after a drill or incident. The stop blocks mutating tools, refuses worker claims, releases remote leases, revokes desktop grants and kills sandbox containers.

1. Check why: `GET /v1/audit?type=emergency_stop.activated` shows who, when and the reason.
2. Resolve the cause, then release from the dashboard or `DELETE /v1/emergency-stop` (admin).
3. Released work resumes from the queue; desktop grants and revoked workers do **not** come back.
