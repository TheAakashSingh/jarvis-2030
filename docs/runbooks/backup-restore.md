# Runbook: backup and disaster recovery

- Take a backup: `python scripts/backup.py create ./backups --passphrase-env JARVIS_BACKUP_PASSPHRASE`.
- Verify it: `python scripts/backup.py verify ./backups/<file>`.
- Restore into an empty data directory: `python scripts/backup.py restore ./backups/<file> ./data-restored`, point the `JARVIS_*_DB_PATH` settings at it and start the core.
- Prove the procedure works: `python scripts/dr_drill.py` (creates data, backs up, destroys, restores, verifies the audit chain, tasks and memory, and prints the measured restore time). Run it after every release.
- After a restore, expect work since the last backup to be gone: RPO is the backup interval.
