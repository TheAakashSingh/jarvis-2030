# Runbook: audit chain broken (JarvisAuditChainBroken)

Treat as a possible integrity incident.

1. Activate the emergency stop (dashboard Emergency screen or `POST /v1/emergency-stop`).
2. `GET /v1/audit/verify` reports the first bad sequence and reason (gap, previous-hash mismatch, content mismatch).
3. Copy the audit DB and the host auth logs somewhere read-only before touching anything.
4. Compare against the last backup (`scripts/dr_drill.py` shows how to verify one). If the break is only in events newer than the backup, the backup is the trusted prefix.
5. Rotate `JARVIS_API_TOKEN` and `JARVIS_ADMIN_TOKEN`, then release the stop only after you understand the cause.
