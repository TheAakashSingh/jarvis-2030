"""Whole-system backup, verification and restore (the disaster-recovery path).

An archive holds consistent SQLite snapshots (via the SQLite online-backup API, so the live core
can keep running) of every database, the sealed evidence directory and the remote-signing key,
plus a manifest of SHA-256 hashes. It can be encrypted with a passphrase (scrypt + AES-GCM).

Not included, on purpose: API/admin tokens and `JARVIS_MEMORY_ENCRYPTION_KEY`. Keep those in your
secret manager; encrypted memory is unreadable without its key. Restoring a whole-system backup
returns every store to the backup moment, including memories deleted afterwards; use
`jarvis-memory restore` when deletions must be re-applied.
"""
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from jarvis_core.audit import AuditLog
from jarvis_core.config import Settings

MAGIC = b"JBK1"
MANIFEST = "manifest.json"
DATABASES = {  # archive name -> Settings attribute
    "memory.db": "memory_db_path",
    "tasks.db": "task_db_path",
    "approvals.db": "approval_db_path",
    "audit.db": "audit_db_path",
    "conversations.db": "conversation_db_path",
    "remote_workers.db": "remote_db_path",
}
MAX_ARCHIVE_BYTES = 2_000_000_000


class BackupError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _snapshot(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src, \
            sqlite3.connect(destination) as dst:
        src.backup(dst)
    # sqlite3's context manager commits but does not close; close explicitly.
    for connection in (src, dst):
        connection.close()


def _derive(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode())


def encrypt(data: bytes, passphrase: str) -> bytes:
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_derive(passphrase, salt)).encrypt(nonce, data, MAGIC)


def decrypt(blob: bytes, passphrase: str) -> bytes:
    if blob[:4] != MAGIC or len(blob) < 32:
        raise BackupError("Not an encrypted JARVIS backup")
    salt, nonce, body = blob[4:20], blob[20:32], blob[32:]
    try:
        return AESGCM(_derive(passphrase, salt)).decrypt(nonce, body, MAGIC)
    except InvalidTag as exc:
        raise BackupError("Wrong passphrase or corrupted backup") from exc


def create_backup(settings: Settings, destination: str | Path,
                  passphrase: str | None = None) -> Path:
    """Write a new archive into `destination` (a directory) and return its path."""
    directory = Path(destination)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"jarvis-backup-{stamp}.tar.gz{'.enc' if passphrase else ''}"
    with tempfile.TemporaryDirectory(prefix="jarvis-backup-") as scratch_name:
        scratch = Path(scratch_name) / "payload"
        scratch.mkdir()
        for name, attribute in DATABASES.items():
            source = Path(getattr(settings, attribute)).expanduser()
            if source.is_file():
                _snapshot(source, scratch / name)
        evidence = settings.evidence_dir
        if evidence and Path(evidence).expanduser().is_dir():
            shutil.copytree(Path(evidence).expanduser(), scratch / "evidence", symlinks=False,
                            ignore=lambda _d, names: [n for n in names if n.startswith(".")])
        key = Path(settings.remote_signing_key_path).expanduser()
        if key.is_file():
            shutil.copy2(key, scratch / "remote_signing.key")
        files = [
            {"path": str(p.relative_to(scratch)), "size": p.stat().st_size, "sha256": _sha256(p)}
            for p in sorted(scratch.rglob("*")) if p.is_file() and not p.is_symlink()
        ]
        if not files:
            raise BackupError("Nothing to back up: no databases or evidence found")
        manifest = {"version": 1, "created_at": int(time.time()), "files": files}
        (scratch / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            archive.add(scratch, arcname=".", recursive=True)
        payload = buffer.getvalue()
    if passphrase:
        payload = encrypt(payload, passphrase)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(payload)
    return target


def _extract(archive_path: Path, passphrase: str | None, into: Path) -> dict[str, Any]:
    if archive_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise BackupError("Archive is unreasonably large")
    blob = archive_path.read_bytes()
    if blob[:4] == MAGIC:
        if not passphrase:
            raise BackupError("This backup is encrypted; a passphrase is required")
        blob = decrypt(blob, passphrase)
    try:
        archive = tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz")
    except tarfile.TarError as exc:
        raise BackupError("Backup is not a readable archive") from exc
    with archive:
        for member in archive.getmembers():
            name = Path(member.name)
            if name.is_absolute() or ".." in name.parts or not (member.isreg() or member.isdir()):
                raise BackupError(f"Unsafe archive member: {member.name!r}")
        archive.extractall(into, filter="data")
    manifest_path = into / MANIFEST
    if not manifest_path.is_file():
        raise BackupError("Backup has no manifest")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    return manifest


def _check(payload: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    problems: list[str] = []
    listed = {entry["path"] for entry in manifest["files"]}
    actual = {str(p.relative_to(payload)) for p in payload.rglob("*")
              if p.is_file() and str(p.relative_to(payload)) != MANIFEST}
    if actual != listed:
        problems.append(f"file set differs from manifest: {sorted(actual ^ listed)}")
    for entry in manifest["files"]:
        path = payload / entry["path"]
        if path.is_file() and _sha256(path) != entry["sha256"]:
            problems.append(f"hash mismatch: {entry['path']}")
    audit_events = None
    for name in DATABASES:
        path = payload / name
        if not path.is_file():
            continue
        with sqlite3.connect(path) as connection:
            result = connection.execute("PRAGMA integrity_check").fetchone()[0]
        connection.close()
        if result != "ok":
            problems.append(f"{name}: integrity_check {result}")
    if (payload / "audit.db").is_file():
        report = AuditLog(str(payload / "audit.db")).verify()
        if not report["valid"]:
            problems.append(f"audit chain invalid: {report.get('reason')}")
        audit_events = report["events_checked"]
    return {"ok": not problems, "problems": problems, "files": len(manifest["files"]),
            "created_at": manifest["created_at"], "audit_events": audit_events}


def verify_backup(archive_path: str | Path, passphrase: str | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="jarvis-verify-") as scratch:
        manifest = _extract(Path(archive_path), passphrase, Path(scratch))
        return _check(Path(scratch), manifest)


def restore_backup(archive_path: str | Path, target: str | Path,
                   passphrase: str | None = None) -> dict[str, Any]:
    """Verify, then extract into an empty `target` directory. Never overwrites live data."""
    destination = Path(target)
    if destination.exists() and any(destination.iterdir()):
        raise BackupError("Restore target must be empty; refusing to overwrite data")
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="jarvis-restore-") as scratch_name:
        scratch = Path(scratch_name)
        manifest = _extract(Path(archive_path), passphrase, scratch)
        report = _check(scratch, manifest)
        if not report["ok"]:
            raise BackupError("Backup failed verification: " + "; ".join(report["problems"]))
        destination.mkdir(parents=True, exist_ok=True, mode=0o700)
        for entry in manifest["files"]:
            source = scratch / entry["path"]
            out = destination / entry["path"]
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, out)
            if out.suffix in {".db", ".key"}:
                out.chmod(0o600)
    report["restored_to"] = str(destination)
    report["restore_seconds"] = round(time.perf_counter() - started, 3)
    return report
