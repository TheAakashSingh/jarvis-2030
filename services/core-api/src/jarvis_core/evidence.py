"""Immutable evidence for worker jobs.

Each job writes files into its own directory; sealing hashes every regular file into a manifest
and records a digest over that list. Approvals that act on evidence (applying a diff) bind to
the digest, and reads re-verify the hashes, so tampering after the fact is detected.
Symlinks, special files and oversized files are never admitted.
"""
import hashlib
import json
import os
import re
import stat
import time
import uuid
from pathlib import Path
from typing import Any

_ID = re.compile(r"^[0-9a-f]{32}$")
_NAME = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,199}$")
MANIFEST = "manifest.json"


class EvidenceError(ValueError):
    pass


def _digest_of(files: list[dict[str, Any]]) -> str:
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


class EvidenceStore:
    def __init__(self, base_dir: str | Path, max_file_bytes: int = 10_000_000,
                 max_total_bytes: int = 50_000_000, max_files: int = 500) -> None:
        self.base = Path(base_dir)
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.max_files = max_files

    def create(self) -> tuple[str, Path]:
        evidence_id = uuid.uuid4().hex
        directory = self.base / evidence_id
        directory.mkdir(parents=True, mode=0o700)
        return evidence_id, directory

    def directory(self, evidence_id: str) -> Path:
        if not isinstance(evidence_id, str) or not _ID.fullmatch(evidence_id):
            raise EvidenceError("Invalid evidence id")
        directory = self.base / evidence_id
        if not directory.is_dir():
            raise EvidenceError("Evidence not found")
        return directory

    def seal(self, evidence_id: str, metadata: dict[str, Any]) -> dict[str, Any]:
        directory = self.directory(evidence_id)
        if (directory / MANIFEST).exists():
            raise EvidenceError("Evidence is already sealed")
        files: list[dict[str, Any]] = []
        dropped: list[dict[str, str]] = []
        total = 0
        for root, dirs, names in os.walk(directory, followlinks=False):
            dirs.sort()
            for name in sorted(names):
                path = Path(root) / name
                relative = str(path.relative_to(directory))
                info = os.lstat(path)
                if not stat.S_ISREG(info.st_mode):
                    path.unlink()
                    dropped.append({"name": relative, "reason": "not a regular file"})
                elif (info.st_size > self.max_file_bytes
                      or total + info.st_size > self.max_total_bytes
                      or len(files) >= self.max_files):
                    path.unlink()
                    dropped.append({"name": relative, "reason": "over the evidence size limit"})
                else:
                    total += info.st_size
                    files.append({"name": relative, "size": info.st_size,
                                  "sha256": sha256_file(path)})
        manifest = {
            "id": evidence_id,
            "created_at": int(time.time()),
            "metadata": metadata,
            "files": files,
            "dropped": dropped,
            "manifest_sha256": _digest_of(files),
        }
        (directory / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        return manifest

    def manifest(self, evidence_id: str) -> dict[str, Any]:
        path = self.directory(evidence_id) / MANIFEST
        if not path.is_file():
            raise EvidenceError("Evidence is not sealed")
        loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return loaded

    def verify(self, evidence_id: str) -> bool:
        """True only if the manifest digest and every file hash still match."""
        directory = self.directory(evidence_id)
        manifest = self.manifest(evidence_id)
        if _digest_of(manifest["files"]) != manifest["manifest_sha256"]:
            return False
        for item in manifest["files"]:
            path = directory / item["name"]
            try:
                if not stat.S_ISREG(os.lstat(path).st_mode):
                    return False
                if sha256_file(path) != item["sha256"]:
                    return False
            except OSError:
                return False
        return True

    def file_path(self, evidence_id: str, name: str) -> Path:
        directory = self.directory(evidence_id)
        if not isinstance(name, str) or not _NAME.fullmatch(name) or ".." in name.split("/"):
            raise EvidenceError("Invalid evidence file name")
        listed = {item["name"] for item in self.manifest(evidence_id)["files"]}
        if name not in listed:
            raise EvidenceError("File is not part of this evidence")
        path = directory / name
        if not path.is_file() or path.is_symlink():
            raise EvidenceError("Evidence file is missing")
        return path

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.base.is_dir():
            return []
        items = []
        for entry in self.base.iterdir():
            if _ID.fullmatch(entry.name) and (entry / MANIFEST).is_file():
                manifest = json.loads((entry / MANIFEST).read_text(encoding="utf-8"))
                items.append({
                    "id": manifest["id"], "created_at": manifest["created_at"],
                    "kind": manifest["metadata"].get("kind"),
                    "summary": manifest["metadata"].get("summary"),
                    "files": len(manifest["files"]),
                    "manifest_sha256": manifest["manifest_sha256"],
                })
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items[:limit]
