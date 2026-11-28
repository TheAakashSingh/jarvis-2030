"""Path-confined, read-only access to the user's workspace.

Every path is resolved with symlinks followed and must land inside the workspace root, so
`..`, absolute paths, symlinks and mount tricks cannot reach anything outside it. Secrets that
commonly live beside code (dotenv files, keys, `.git`, cloud credentials) and JARVIS's own data
directories are never listed or read, even though they are inside the root. Reads are bounded
and refuse non-regular files so a FIFO or device cannot hang the worker.
"""
import fnmatch
import hashlib
import os
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any

DEFAULT_MAX_READ_BYTES = 256_000
DEFAULT_MAX_LIST_ENTRIES = 500
MAX_LIST_DEPTH = 3

DENIED_NAMES = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    ".netrc", ".pgpass", ".npmrc", ".pypirc", ".git", ".ssh", ".aws", ".gnupg", ".kube",
    "credentials", "credentials.*", "secrets", "secrets.*", "*.kdbx",
)


class WorkspaceError(ValueError):
    """The request is invalid or outside what the workspace tools may touch."""


class Workspace:
    def __init__(
        self,
        root: str | Path,
        denied_paths: Iterable[str | Path] = (),
        max_read_bytes: int = DEFAULT_MAX_READ_BYTES,
        max_list_entries: int = DEFAULT_MAX_LIST_ENTRIES,
    ) -> None:
        self.configured_root = Path(root)
        self.max_read_bytes = max_read_bytes
        self.max_list_entries = max_list_entries
        self._denied = [Path(os.path.realpath(path)) for path in denied_paths]

    @property
    def root(self) -> Path:
        try:
            resolved = Path(os.path.realpath(self.configured_root))
        except OSError as exc:  # pragma: no cover - defensive
            raise WorkspaceError("Workspace is not accessible") from exc
        if not resolved.is_dir():
            raise WorkspaceError("Workspace directory does not exist")
        return resolved

    # ------------------------------------------------------------------ confinement
    def is_denied_name(self, name: str) -> bool:
        lowered = name.lower()
        return any(fnmatch.fnmatch(lowered, pattern) for pattern in DENIED_NAMES)

    def _check(self, root: Path, resolved: Path) -> Path:
        try:
            relative = resolved.relative_to(root)
        except ValueError as exc:
            raise WorkspaceError("Path is outside the workspace") from exc
        if any(self.is_denied_name(part) for part in relative.parts):
            raise WorkspaceError("Access to this path is not permitted")
        for denied in self._denied:
            if resolved == denied or denied in resolved.parents:
                raise WorkspaceError("Access to this path is not permitted")
        return resolved

    def is_allowed(self, path: Path) -> bool:
        """True if an absolute path is inside the root and not a protected name or directory."""
        try:
            self._check(self.root, path)
        except WorkspaceError:
            return False
        return True

    def resolve(self, requested: str, *, must_exist: bool = True) -> Path:
        """Resolve a user-supplied path to a confined absolute path or raise."""
        if not isinstance(requested, str) or not requested or "\x00" in requested:
            raise WorkspaceError("path must be a non-empty string without NUL bytes")
        if len(requested) > 1000:
            raise WorkspaceError("path is too long")
        root = self.root
        candidate = Path(requested)
        joined = candidate if candidate.is_absolute() else root / candidate
        try:
            resolved = Path(os.path.realpath(joined, strict=must_exist))
        except FileNotFoundError as exc:
            raise WorkspaceError("Path does not exist") from exc
        except OSError as exc:
            raise WorkspaceError("Path could not be resolved") from exc
        return self._check(root, resolved)

    def relative(self, resolved: Path) -> str:
        relative = resolved.relative_to(self.root)
        return str(relative) if str(relative) != "." else "."

    # ------------------------------------------------------------------ operations
    def list(
        self, path: str = ".", recursive: bool = False, limit: int | None = None
    ) -> dict[str, Any]:
        cap = min(limit or self.max_list_entries, self.max_list_entries)
        target = self.resolve(path)
        if not target.is_dir():
            raise WorkspaceError("Path is not a directory")
        root = self.root
        entries: list[dict[str, Any]] = []
        hidden = 0
        truncated = False
        stack: list[tuple[Path, int]] = [(target, 0)]
        while stack:
            directory, depth = stack.pop(0)
            try:
                children = sorted(os.scandir(directory), key=lambda item: item.name)
            except OSError as exc:
                raise WorkspaceError("Directory could not be read") from exc
            for child in children:
                child_path = Path(child.path)
                try:
                    # Children of a resolved directory are lexically inside the root; a
                    # symlink child is checked by its own name and never followed.
                    self._check(root, child_path)
                except WorkspaceError:
                    hidden += 1
                    continue
                if len(entries) >= cap:
                    truncated = True
                    stack.clear()
                    break
                entry = self._describe(child, root)
                entries.append(entry)
                if recursive and entry["type"] == "dir" and depth + 1 < MAX_LIST_DEPTH:
                    stack.append((child_path, depth + 1))
        return {
            "path": self.relative(target),
            "entries": entries,
            "hidden_entries": hidden,
            "truncated": truncated,
        }

    def _describe(self, child: os.DirEntry[str], root: Path) -> dict[str, Any]:
        name = str(Path(child.path).relative_to(root))
        if child.is_symlink():
            # Symlinks are reported but never followed, so a link cannot leak where it points.
            return {"name": name, "type": "symlink"}
        info = child.stat(follow_symlinks=False)
        kind = "dir" if stat.S_ISDIR(info.st_mode) else (
            "file" if stat.S_ISREG(info.st_mode) else "other")
        entry: dict[str, Any] = {"name": name, "type": kind, "modified": int(info.st_mtime)}
        if kind == "file":
            entry["size"] = info.st_size
        return entry

    def read(self, path: str, offset: int = 0, max_bytes: int | None = None) -> dict[str, Any]:
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise WorkspaceError("offset must be a non-negative integer")
        limit = self.max_read_bytes if max_bytes is None else max_bytes
        valid = isinstance(limit, int) and not isinstance(limit, bool)
        if not valid or not 1 <= limit <= self.max_read_bytes:
            raise WorkspaceError(f"max_bytes must be between 1 and {self.max_read_bytes}")
        target = self.resolve(path)
        root = self.root
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            descriptor = os.open(target, flags)
        except OSError as exc:
            raise WorkspaceError("File could not be opened") from exc
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise WorkspaceError("Path is not a regular file")
            # Re-check where the open descriptor really points, closing the check/open race.
            proc_path = f"/proc/self/fd/{descriptor}"
            if os.path.exists(proc_path):
                self._check(root, Path(os.path.realpath(proc_path)))
            os.lseek(descriptor, offset, os.SEEK_SET)
            data = b""
            while len(data) <= limit:
                block = os.read(descriptor, limit + 1 - len(data))
                if not block:
                    break
                data += block
        finally:
            os.close(descriptor)
        truncated = len(data) > limit
        data = data[:limit]
        if b"\x00" in data[:8192]:
            raise WorkspaceError("File looks binary and cannot be returned as text")
        return {
            "path": self.relative(target),
            "size": info.st_size,
            "offset": offset,
            "returned_bytes": len(data),
            "truncated": truncated,
            "sha256": hashlib.sha256(data).hexdigest(),
            "content": data.decode("utf-8", errors="replace"),
        }
