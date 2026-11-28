#!/usr/bin/env python3
"""Create, verify and restore whole-system backups (see docs/runbooks/backup-restore.md).

  backup.py create DIR [--passphrase-env VAR]
  backup.py verify ARCHIVE [--passphrase-env VAR]
  backup.py restore ARCHIVE EMPTY_DIR [--passphrase-env VAR]
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/core-api/src"))

from jarvis_core.backup import BackupError, create_backup, restore_backup, verify_backup  # noqa: E402
from jarvis_core.config import Settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["create", "verify", "restore"])
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--passphrase-env", help="environment variable holding the passphrase")
    args = parser.parse_args(argv)
    passphrase = os.environ.get(args.passphrase_env) if args.passphrase_env else None
    if args.passphrase_env and not passphrase:
        print(f"{args.passphrase_env} is not set", file=sys.stderr)
        return 2
    try:
        if args.command == "create":
            if not passphrase:
                print("warning: creating an UNENCRYPTED backup", file=sys.stderr)
            result: object = {"archive": str(create_backup(Settings(), args.paths[0], passphrase))}
        elif args.command == "verify":
            result = verify_backup(args.paths[0], passphrase)
        else:
            if len(args.paths) != 2:
                parser.error("restore needs ARCHIVE and EMPTY_DIR")
            result = restore_backup(args.paths[0], args.paths[1], passphrase)
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
