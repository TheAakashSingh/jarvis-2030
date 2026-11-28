"""Local memory store with provenance, enforced retention, encryption and verified deletion.

Lifecycle guarantees (see docs/adr/0006):

* Every record carries provenance (who/what created it) and an ``expires_at`` derived from its
  retention class. Expired records are never returned and are physically purged.
* Sensitive records are AES-256-GCM encrypted at rest, never enter the search index, and are
  only readable in plaintext through :meth:`SQLiteMemoryStore.reveal`. Without a key the store
  refuses to save them (fail closed).
* Deleting a record removes it from the primary table, the derived full-text index and the
  search cache in one transaction, and records a content-free tombstone in the deletion
  ledger so a restored backup cannot resurrect it.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, Field, field_validator

MEMORY_KIND_PATTERN = "^(working|episodic|semantic|procedural|preference)$"
RETENTION_PATTERN = "^(session|standard|long_term)$"
REDACTED = "[encrypted]"
PROVENANCE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
SCHEMA_VERSION = 2
SEARCH_CACHE_SECONDS = 5.0
SEARCH_CACHE_ENTRIES = 128
MAX_INDEXABLE = 5000


class EncryptionUnavailable(ValueError):
    """A sensitive record was written but no encryption key is configured."""


class DecryptionError(RuntimeError):
    pass


class BackupError(RuntimeError):
    pass


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    kind: str = Field(default="episodic", pattern=MEMORY_KIND_PATTERN)
    source: str = Field(default="user", min_length=1, max_length=200)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    retention: str = Field(default="standard", pattern=RETENTION_PATTERN)
    sensitive: bool = False
    provenance: dict[str, str] = Field(default_factory=dict)

    @field_validator("provenance")
    @classmethod
    def _validate_provenance(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 10:
            raise ValueError("provenance may contain at most 10 entries")
        for key, item in value.items():
            if not PROVENANCE_KEY.fullmatch(key):
                raise ValueError(f"invalid provenance key: {key!r}")
            if len(item) > 200:
                raise ValueError("provenance values must be at most 200 characters")
        return value


@dataclass(frozen=True)
class RetentionPolicy:
    """Seconds each retention class lives; ``None`` means keep until deleted."""

    session_seconds: int | None = 24 * 3600
    standard_seconds: int | None = 365 * 24 * 3600
    long_term_seconds: int | None = None

    def expires_at(self, retention: str, now: datetime) -> datetime | None:
        seconds = {
            "session": self.session_seconds,
            "standard": self.standard_seconds,
            "long_term": self.long_term_seconds,
        }[retention]
        return None if seconds is None else now + timedelta(seconds=seconds)


class MemoryCipher:
    """AES-256-GCM field encryption. Keys are urlsafe-base64 encoded 32 byte values."""

    PREFIX = "enc:v1:"
    AAD = b"jarvis-memory-v1"

    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("memory encryption key must decode to exactly 32 bytes")
        self._aes = AESGCM(key)

    @classmethod
    def from_key(cls, encoded: str) -> "MemoryCipher":
        try:
            key = base64.urlsafe_b64decode(encoded.encode())
        except ValueError as exc:
            raise ValueError("memory encryption key is not valid urlsafe base64") from exc
        return cls(key)

    @staticmethod
    def generate_key() -> str:
        return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()

    def encrypt(self, plaintext: str) -> str:
        nonce = secrets.token_bytes(12)
        blob = nonce + self._aes.encrypt(nonce, plaintext.encode(), self.AAD)
        return self.PREFIX + base64.urlsafe_b64encode(blob).decode()

    def decrypt(self, token: str) -> str:
        if not token.startswith(self.PREFIX):
            raise DecryptionError("value is not an encrypted memory field")
        try:
            blob = base64.urlsafe_b64decode(token[len(self.PREFIX):].encode())
            return self._aes.decrypt(blob[:12], blob[12:], self.AAD).decode()
        except (InvalidTag, ValueError) as exc:
            raise DecryptionError("memory record failed authentication") from exc


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class _CacheEntry:
    generation: int
    valid_until: float
    earliest_expiry: str | None = None  # a cached result must not outlive its records
    items: list[dict[str, Any]] = field(default_factory=list)


class SQLiteMemoryStore:
    """Local memory store; semantic ranking lives in ``semantic.py`` behind a flag."""

    def __init__(
        self,
        database_path: str,
        *,
        retention: RetentionPolicy | None = None,
        cipher: MemoryCipher | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.database_path = database_path
        self.retention = retention or RetentionPolicy()
        self.cipher = cipher
        self.clock = clock
        self._generation = 0
        self._cache: dict[tuple[str, int], _CacheEntry] = {}
        Path(database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            self.fts_available = self._init_schema(connection)

    # ---- schema -------------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA secure_delete = ON")
        return connection

    @staticmethod
    def _init_schema(connection: sqlite3.Connection) -> bool:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    source TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    retention TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(memories)")}
            for name, ddl in (
                ("provenance", "TEXT NOT NULL DEFAULT '{}'"),
                ("expires_at", "TEXT"),
                ("sensitive", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    connection.execute(f"ALTER TABLE memories ADD COLUMN {name} {ddl}")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS deletion_ledger (
                    memory_id INTEGER PRIMARY KEY,
                    deleted_at TEXT NOT NULL,
                    reason TEXT NOT NULL
                )
                """
            )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        try:
            with connection:
                connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(content)"
                )
                connection.execute(
                    """INSERT INTO memory_fts(rowid, content)
                       SELECT id, content FROM memories
                       WHERE sensitive = 0 AND id NOT IN (SELECT rowid FROM memory_fts)"""
                )
        except sqlite3.OperationalError:
            return False
        return True

    # ---- helpers ------------------------------------------------------------------------
    def _public(self, row: sqlite3.Row, reveal: bool = False) -> dict[str, Any]:
        item = dict(row)
        item["sensitive"] = bool(item["sensitive"])
        item["provenance"] = json.loads(item["provenance"] or "{}")
        if item["sensitive"]:
            if reveal:
                if self.cipher is None:
                    raise EncryptionUnavailable("no memory encryption key is configured")
                item["content"] = self.cipher.decrypt(item["content"])
            else:
                item["content"] = REDACTED
        return item

    def _invalidate(self) -> None:
        self._generation += 1
        self._cache.clear()

    def _live_clause(self) -> tuple[str, list[str]]:
        return "(expires_at IS NULL OR expires_at > ?)", [self.clock().isoformat()]

    # ---- writes -------------------------------------------------------------------------
    def add(self, record: MemoryCreate) -> dict[str, Any]:
        if record.sensitive and self.cipher is None:
            raise EncryptionUnavailable(
                "sensitive memories require JARVIS_MEMORY_ENCRYPTION_KEY; refusing to store them"
            )
        now = self.clock()
        expires = self.retention.expires_at(record.retention, now)
        stored = self.cipher.encrypt(record.content) if record.sensitive and self.cipher \
            else record.content
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """INSERT INTO memories
                   (content, kind, source, confidence, retention, created_at,
                    provenance, expires_at, sensitive)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (stored, record.kind, record.source, record.confidence, record.retention,
                 now.isoformat(), json.dumps(record.provenance, sort_keys=True),
                 expires.isoformat() if expires else None, int(record.sensitive)),
            )
            memory_id = cursor.lastrowid
            if self.fts_available and not record.sensitive:
                connection.execute(
                    "INSERT INTO memory_fts(rowid, content) VALUES (?, ?)",
                    (memory_id, record.content),
                )
            row = connection.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        self._invalidate()
        return self._public(row)

    def _delete_ids(self, connection: sqlite3.Connection, ids: list[int], reason: str) -> int:
        removed = 0
        deleted_at = self.clock().isoformat()
        for memory_id in ids:
            cursor = connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            if cursor.rowcount == 1:
                removed += 1
                if self.fts_available:
                    connection.execute("DELETE FROM memory_fts WHERE rowid = ?", (memory_id,))
                connection.execute(
                    "INSERT OR REPLACE INTO deletion_ledger VALUES (?, ?, ?)",
                    (memory_id, deleted_at, reason),
                )
        return removed

    def delete(self, memory_id: int, reason: str = "user") -> bool:
        with closing(self._connect()) as connection, connection:
            removed = self._delete_ids(connection, [memory_id], reason)
        self._invalidate()
        return removed == 1

    def purge_expired(self) -> int:
        """Physically remove every record whose retention has elapsed."""
        with closing(self._connect()) as connection, connection:
            ids = [
                row["id"]
                for row in connection.execute(
                    "SELECT id FROM memories WHERE expires_at IS NOT NULL AND expires_at <= ?",
                    (self.clock().isoformat(),),
                )
            ]
            removed = self._delete_ids(connection, ids, "expired")
        if removed:
            self._invalidate()
        return removed

    # ---- reads --------------------------------------------------------------------------
    def reveal(self, memory_id: int) -> dict[str, Any] | None:
        live, params = self._live_clause()
        with closing(self._connect()) as connection:
            row = connection.execute(
                f"SELECT * FROM memories WHERE id = ? AND {live}", [memory_id, *params]
            ).fetchone()
        return None if row is None else self._public(row, reveal=True)

    def export_all(self, limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        live, params = self._live_clause()
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"SELECT * FROM memories WHERE {live} ORDER BY id ASC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return [self._public(row) for row in rows]

    @staticmethod
    def _fts_query(query: str) -> str | None:
        tokens = re.findall(r"\w+", query.lower())
        return None if not tokens else '"' + " ".join(tokens) + '"*'

    def search(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        key = (query, limit)
        entry = self._cache.get(key)
        if (
            entry
            and entry.generation == self._generation
            and time.monotonic() < entry.valid_until
            and (entry.earliest_expiry is None or self.clock().isoformat() < entry.earliest_expiry)
        ):
            return [dict(item) for item in entry.items]
        live, params = self._live_clause()
        live = live.replace("expires_at", "m.expires_at")
        with closing(self._connect()) as connection:
            fts = self._fts_query(query)
            if not query:
                rows = connection.execute(
                    f"SELECT m.* FROM memories m WHERE {live} ORDER BY m.id DESC LIMIT ?",
                    [*params, limit],
                ).fetchall()
            elif self.fts_available and fts:
                rows = connection.execute(
                    f"""SELECT m.* FROM memory_fts f JOIN memories m ON m.id = f.rowid
                        WHERE memory_fts MATCH ? AND {live} ORDER BY m.id DESC LIMIT ?""",
                    [fts, *params, limit],
                ).fetchall()
            else:
                rows = connection.execute(
                    f"""SELECT m.* FROM memories m
                        WHERE m.sensitive = 0 AND m.content LIKE ? AND {live}
                        ORDER BY m.id DESC LIMIT ?""",
                    [f"%{query}%", *params, limit],
                ).fetchall()
        items = [self._public(row) for row in rows]
        if len(self._cache) >= SEARCH_CACHE_ENTRIES:
            self._cache.clear()
        expiries = [i["expires_at"] for i in items if i["expires_at"]]
        self._cache[key] = _CacheEntry(
            self._generation,
            time.monotonic() + SEARCH_CACHE_SECONDS,
            min(expiries) if expiries else None,
            [dict(i) for i in items],
        )
        return items

    def indexable(self, limit: int = MAX_INDEXABLE) -> list[tuple[int, str]]:
        """Plaintext, non-sensitive, unexpired records eligible for semantic indexing."""
        live, params = self._live_clause()
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"SELECT id, content FROM memories WHERE sensitive = 0 AND {live} "
                "ORDER BY id DESC LIMIT ?",
                [*params, limit],
            ).fetchall()
        return [(row["id"], row["content"]) for row in rows]

    def verify_deleted(self, memory_id: int) -> dict[str, Any]:
        """Prove a record is gone from the primary table, the index and the cache."""
        with closing(self._connect()) as connection:
            primary = connection.execute(
                "SELECT 1 FROM memories WHERE id = ?", (memory_id,)
            ).fetchone() is not None
            indexed = self.fts_available and connection.execute(
                "SELECT 1 FROM memory_fts WHERE rowid = ?", (memory_id,)
            ).fetchone() is not None
            ledger = connection.execute(
                "SELECT deleted_at, reason FROM deletion_ledger WHERE memory_id = ?",
                (memory_id,),
            ).fetchone()
        cached = any(
            item["id"] == memory_id for entry in self._cache.values() for item in entry.items
        )
        return {
            "id": memory_id,
            "in_primary_store": primary,
            "in_search_index": bool(indexed),
            "in_cache": cached,
            "ledger": dict(ledger) if ledger else None,
            "clean": not (primary or indexed or cached),
        }

    # ---- backup / restore ---------------------------------------------------------------
    def backup(self, destination: str) -> dict[str, Any]:
        """Write a consistent copy plus a SHA-256 manifest. Refuses to overwrite."""
        target = Path(destination).expanduser()
        manifest_path = target.with_name(target.name + ".manifest.json")
        if target.exists() or manifest_path.exists():
            raise BackupError(f"refusing to overwrite existing backup at {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as source, closing(sqlite3.connect(target)) as copy:
            source.backup(copy)
            count = copy.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            encrypted = copy.execute(
                "SELECT COUNT(*) FROM memories WHERE sensitive = 1"
            ).fetchone()[0]
        os.chmod(target, 0o600)
        manifest = {
            "format": "jarvis-memory-backup",
            "schema_version": SCHEMA_VERSION,
            "created_at": self.clock().isoformat(),
            "records": count,
            "encrypted_records": encrypted,
            "sha256": _sha256(target),
        }
        manifest_path.write_text(json.dumps(manifest, indent=2))
        os.chmod(manifest_path, 0o600)
        return manifest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def restore_backup(source: str, database_path: str) -> dict[str, Any]:
    """Replace ``database_path`` with a verified backup and re-apply later deletions.

    The backup is checked against its manifest and SQLite's integrity check before anything
    is touched. Tombstones from the live database are replayed onto the restored copy so a
    record deleted after the backup was taken stays deleted. The swap is an atomic rename
    and the previous file is not kept (it would still hold deleted content). Stop the API
    before restoring.
    """
    backup = Path(source).expanduser()
    manifest_path = backup.with_name(backup.name + ".manifest.json")
    if not backup.is_file() or not manifest_path.is_file():
        raise BackupError("backup file or manifest is missing")
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("format") != "jarvis-memory-backup":
        raise BackupError("unrecognised backup manifest")
    if manifest.get("sha256") != _sha256(backup):
        raise BackupError("backup checksum mismatch; refusing to restore")

    target = Path(database_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tombstones: list[tuple[int, str, str]] = []
    if target.exists():
        with closing(sqlite3.connect(target)) as live:
            if live.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'deletion_ledger'"
            ).fetchone():
                tombstones = [tuple(r) for r in live.execute("SELECT * FROM deletion_ledger")]

    descriptor, temporary_name = tempfile.mkstemp(dir=target.parent, suffix=".restore")
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with closing(sqlite3.connect(backup)) as source_db, \
                closing(sqlite3.connect(temporary)) as restored:
            if source_db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("backup failed SQLite integrity check")
            source_db.backup(restored)
        reapplied = _replay_tombstones(temporary, tombstones)
        with closing(sqlite3.connect(temporary)) as check:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("restored database failed integrity check")
            records = check.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return {"restored_records": records, "reapplied_deletions": reapplied,
            "backup_created_at": manifest.get("created_at")}


def _replay_tombstones(database: Path, tombstones: list[tuple[int, str, str]]) -> int:
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.row_factory = sqlite3.Row
        SQLiteMemoryStore._init_schema(connection)
        applied = 0
        for memory_id, deleted_at, reason in tombstones:
            if connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,)).rowcount:
                applied += 1
            try:
                connection.execute("DELETE FROM memory_fts WHERE rowid = ?", (memory_id,))
            except sqlite3.OperationalError:
                pass
            connection.execute(
                "INSERT OR REPLACE INTO deletion_ledger VALUES (?, ?, ?)",
                (memory_id, deleted_at, reason),
            )
        # Never let a restored (older) sequence hand out an id that was already used.
        highest = connection.execute(
            """SELECT MAX(m) FROM (SELECT MAX(id) AS m FROM memories
               UNION ALL SELECT MAX(memory_id) FROM deletion_ledger)"""
        ).fetchone()[0] or 0
        current = connection.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'memories'"
        ).fetchone()
        if current is None:
            connection.execute("INSERT INTO sqlite_sequence VALUES ('memories', ?)", (highest,))
        elif current[0] < highest:
            connection.execute(
                "UPDATE sqlite_sequence SET seq = ? WHERE name = 'memories'", (highest,)
            )
    return applied


def build_memory_store(
    database_path: str,
    database_url: str | None = None,
    *,
    retention: RetentionPolicy | None = None,
    cipher: MemoryCipher | None = None,
):
    if database_url:
        from jarvis_core.storage import SQLAlchemyMemoryStore

        return SQLAlchemyMemoryStore(database_url, retention=retention)
    return SQLiteMemoryStore(database_path, retention=retention, cipher=cipher)
