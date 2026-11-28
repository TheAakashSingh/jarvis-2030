# Runbook: JARVIS core is down (JarvisDown)

1. `curl -s localhost:8000/health` and `systemctl status jarvis` (or check the container).
2. Read the last log lines; the core refuses to start without `JARVIS_API_TOKEN` and, if enabled, valid `JARVIS_REMOTE_TLS_*` files.
3. Database errors: run the restore drill steps in [backup-restore](backup-restore.md) rather than deleting files.
4. After restart verify `GET /v1/audit/verify` is valid and `GET /v1/settings` shows the emergency stop state you expect (it persists).
5. Tasks that were running resume through lease expiry; nothing needs manual replay.
