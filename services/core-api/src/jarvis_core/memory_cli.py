"""``jarvis-memory``: backup, restore, purge and deletion verification (stop the API to restore)."""
import argparse
import json
import sys

from jarvis_core.config import settings
from jarvis_core.memory import (
    BackupError,
    MemoryCipher,
    RetentionPolicy,
    SQLiteMemoryStore,
    restore_backup,
)


def _store() -> SQLiteMemoryStore:
    cipher = (
        MemoryCipher.from_key(settings.memory_encryption_key)
        if settings.memory_encryption_key
        else None
    )
    return SQLiteMemoryStore(settings.memory_db_path, retention=RetentionPolicy(), cipher=cipher)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jarvis-memory", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    backup = sub.add_parser("backup", help="write a checksummed backup")
    backup.add_argument("destination")
    restore = sub.add_parser("restore", help="restore a verified backup, re-applying deletions")
    restore.add_argument("source")
    sub.add_parser("purge", help="delete expired records")
    verify = sub.add_parser("verify-deletion", help="prove a record is gone everywhere")
    verify.add_argument("memory_id", type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            result = _store().backup(args.destination)
        elif args.command == "restore":
            result = restore_backup(args.source, settings.memory_db_path)
        elif args.command == "purge":
            result = {"purged": _store().purge_expired()}
        else:
            result = _store().verify_deleted(args.memory_id)
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result.get("clean", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
