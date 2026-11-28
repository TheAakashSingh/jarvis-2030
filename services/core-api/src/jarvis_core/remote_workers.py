"""Remote worker identity, leases and signed dispatch.

Trust model (see docs/adr/0011-remote-workers.md):

* A worker is enrolled by an admin under three bindings: its mTLS client-certificate
  fingerprint, an Ed25519 public key for result signatures and a region.
* Every request must arrive over mutual TLS; the fingerprint of the presented certificate
  selects the worker. A revoked or unknown fingerprint gets nothing.
* Jobs leave the core inside signed envelopes carrying a one-time nonce; results come back
  in envelopes signed by the worker and bound to that nonce, so they cannot be forged,
  replayed or applied to another job or worker.
* Leases are the existing task leases: a silent worker loses its job to the next claim, and
  revoking a worker or the emergency stop releases its leases immediately.
"""
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from jarvis_core import envelopes
from jarvis_core.audit import AuditLog
from jarvis_core.orchestration import TaskOrchestrator

WORKER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
REGION = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
MAX_RESULT_ENVELOPE_BYTES = 16_384


class RemoteDenied(PermissionError):
    """Unknown, revoked or mismatched identity (HTTP 403)."""


class RemoteConflict(RuntimeError):
    """Valid worker but the request no longer applies: lost lease, replay, wrong job (409)."""


@dataclass(frozen=True)
class Worker:
    worker_id: str
    region: str
    cert_sha256: str
    public_key: str
    status: str
    registered_by: str
    registered_at: float
    revoked_at: float | None
    last_seen_at: float | None


class WorkerRegistry:
    def __init__(self, database_path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(database_path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS workers (
                    worker_id TEXT PRIMARY KEY, region TEXT NOT NULL,
                    cert_sha256 TEXT NOT NULL UNIQUE, public_key TEXT NOT NULL,
                    status TEXT NOT NULL, registered_by TEXT NOT NULL,
                    registered_at REAL NOT NULL, revoked_at REAL, revoked_by TEXT,
                    last_seen_at REAL);
                CREATE TABLE IF NOT EXISTS jobs (
                    nonce TEXT PRIMARY KEY, task_id TEXT NOT NULL, worker_id TEXT NOT NULL,
                    issued_at REAL NOT NULL, expires_at REAL NOT NULL, consumed_at REAL);
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _worker(row: sqlite3.Row) -> Worker:
        return Worker(
            row["worker_id"], row["region"], row["cert_sha256"], row["public_key"],
            row["status"], row["registered_by"], row["registered_at"], row["revoked_at"],
            row["last_seen_at"])

    def register(self, worker_id: str, region: str, cert_sha256: str, public_key: str,
                 actor: str) -> Worker:
        if not WORKER_ID.fullmatch(worker_id):
            raise ValueError("worker_id must be 1-64 letters, digits, '.', '_' or '-'")
        if not REGION.fullmatch(region):
            raise ValueError("region must be 1-32 lowercase letters, digits or '-'")
        if not SHA256_HEX.fullmatch(cert_sha256):
            raise ValueError("cert_sha256 must be a lowercase hex SHA-256 digest")
        envelopes.load_public_key(public_key)
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO workers (worker_id, region, cert_sha256, public_key, status,"
                    " registered_by, registered_at) VALUES (?,?,?,?, 'active', ?, ?)",
                    (worker_id, region, cert_sha256, public_key, actor, self._clock()))
        except sqlite3.IntegrityError as exc:
            raise ValueError("worker id or certificate is already enrolled") from exc
        worker = self.get(worker_id)
        assert worker is not None
        return worker

    def get(self, worker_id: str) -> Worker | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM workers WHERE worker_id=?", (worker_id,)).fetchone()
        return self._worker(row) if row else None

    def by_fingerprint(self, fingerprint: str) -> Worker | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM workers WHERE cert_sha256=?", (fingerprint,)).fetchone()
        return self._worker(row) if row else None

    def revoke(self, worker_id: str, actor: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE workers SET status='revoked', revoked_at=?, revoked_by=? "
                "WHERE worker_id=? AND status='active'", (self._clock(), actor, worker_id))
        return cursor.rowcount == 1

    def touch(self, worker_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE workers SET last_seen_at=? WHERE worker_id=?", (self._clock(), worker_id))

    def active(self) -> list[Worker]:
        return [w for w in self.list() if w.status == "active"]

    def list(self) -> list[Worker]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM workers ORDER BY registered_at").fetchall()
        return [self._worker(row) for row in rows]

    def state(self, worker: Worker, stale_seconds: float) -> str:
        if worker.status == "revoked":
            return "revoked"
        if worker.last_seen_at is None:
            return "never_seen"
        return "online" if self._clock() - worker.last_seen_at <= stale_seconds else "lost"

    # ------------------------------------------------------------------ job nonces
    def issue_job(self, task_id: UUID, worker_id: str, expires_at: float) -> str:
        nonce = secrets.token_urlsafe(18)
        with self._connect() as connection:
            # A new lease supersedes older, unused nonces for the same task.
            connection.execute(
                "UPDATE jobs SET consumed_at=? WHERE task_id=? AND consumed_at IS NULL",
                (self._clock(), str(task_id)))
            connection.execute(
                "INSERT INTO jobs (nonce, task_id, worker_id, issued_at, expires_at)"
                " VALUES (?,?,?,?,?)", (nonce, str(task_id), worker_id, self._clock(), expires_at))
        return nonce

    def consume_job(self, nonce: str, task_id: str, worker_id: str) -> bool:
        """Atomically mark the nonce used; false if unknown, mismatched or already used."""
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE jobs SET consumed_at=? WHERE nonce=? AND task_id=? AND worker_id=?"
                " AND consumed_at IS NULL", (self._clock(), nonce, task_id, worker_id))
        return cursor.rowcount == 1


class RemoteDispatcher:
    def __init__(
        self,
        orchestrator: TaskOrchestrator,
        registry: WorkerRegistry,
        signing_key: Ed25519PrivateKey,
        audit: AuditLog | None = None,
        emergency_stopped: Callable[[], bool] = lambda: False,
        stale_seconds: float = 90,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.orchestrator = orchestrator
        self.registry = registry
        self._key = signing_key
        self._audit = audit
        self._stopped = emergency_stopped
        self.stale_seconds = stale_seconds
        self._clock = clock

    @property
    def public_key(self) -> str:
        return envelopes.public_key_b64(self._key)

    def _log(self, event: str, actor: str, subject: str,
             details: dict[str, Any] | None = None) -> None:
        if self._audit is not None:
            self._audit.append(event, actor, subject, details)

    # ------------------------------------------------------------------ identity
    def authenticate(self, fingerprint: str | None) -> Worker:
        worker = self.registry.by_fingerprint(fingerprint) if fingerprint else None
        if worker is None:
            self._log("remote.denied", "remote", fingerprint or "no-certificate",
                      {"reason": "unknown certificate"})
            raise RemoteDenied("Unknown worker certificate")
        if worker.status != "active":
            self._log("remote.denied", f"worker:{worker.worker_id}", worker.worker_id,
                      {"reason": "revoked"})
            raise RemoteDenied("Worker has been revoked")
        self.registry.touch(worker.worker_id)
        return worker

    @staticmethod
    def actor(worker: Worker) -> str:
        return f"worker:{worker.worker_id}"

    # ------------------------------------------------------------------ dispatch
    def claim(self, worker: Worker, lease_seconds: int) -> dict[str, Any]:
        if self._stopped():
            return {"stop": True, "reason": "emergency_stop", "job": None}
        task = self.orchestrator.claim_next(
            worker.worker_id, lease_seconds, actor=self.actor(worker),
            region=worker.region, route_regions=True)
        if task is None or task.lease_expires_at is None:
            return {"stop": False, "job": None}
        expires = task.lease_expires_at.timestamp()
        nonce = self.registry.issue_job(task.id, worker.worker_id, expires)
        envelope = envelopes.sign({
            "task_id": str(task.id), "worker_id": worker.worker_id, "region": worker.region,
            "nonce": nonce, "issued_at": self._clock(), "expires_at": expires,
            "lease_seconds": lease_seconds, "goal": task.goal, "constraints": task.constraints,
        }, self._key, "job")
        self._log("remote.job_issued", self.actor(worker), str(task.id), {"nonce": nonce})
        return {"stop": False, "job": envelope}

    def heartbeat(self, worker: Worker, task_id: UUID, lease_seconds: int) -> dict[str, Any]:
        if self._stopped():
            self._release(worker, "Emergency stop released the remote lease.",
                          "task.remote_stopped")
            return {"stop": True, "reason": "emergency_stop"}
        try:
            task = self.orchestrator.extend_lease(
                task_id, worker.worker_id, lease_seconds, actor=self.actor(worker))
        except KeyError as exc:
            raise RemoteConflict("Task not found") from exc
        except (PermissionError, TimeoutError) as exc:
            raise RemoteConflict(str(exc)) from exc
        lease = task.lease_expires_at
        return {"stop": False, "lease_expires_at": lease.timestamp() if lease else None}

    def complete(self, worker: Worker, envelope: dict[str, Any]) -> dict[str, Any]:
        if len(str(envelope)) > MAX_RESULT_ENVELOPE_BYTES:
            raise ValueError("Result envelope is too large")
        try:
            payload = envelopes.verify(
                envelope, envelopes.load_public_key(worker.public_key), "result",
                now=self._clock())
        except envelopes.EnvelopeError as exc:
            self._log("remote.bad_signature", self.actor(worker), worker.worker_id)
            raise RemoteDenied(str(exc)) from exc
        if payload.get("worker_id") != worker.worker_id:
            self._log("remote.identity_mismatch", self.actor(worker), worker.worker_id)
            raise RemoteDenied("Result was signed for a different worker")
        status = payload.get("status")
        task_id, nonce = payload.get("task_id"), payload.get("nonce")
        if status not in {"succeeded", "failed"} or not isinstance(task_id, str) \
                or not isinstance(nonce, str):
            raise ValueError("Malformed result payload")
        if not self.registry.consume_job(nonce, task_id, worker.worker_id):
            self._log("remote.replay_rejected", self.actor(worker), task_id, {"nonce": nonce})
            raise RemoteConflict("Unknown, already used or mismatched job nonce")
        error_code = payload.get("error_code")
        try:
            task = self.orchestrator.finish(
                UUID(task_id), worker.worker_id, succeeded=status == "succeeded",
                error_code=str(error_code)[:64] if error_code else None,
                actor=self.actor(worker))
        except KeyError as exc:
            raise RemoteConflict("Task not found") from exc
        except (PermissionError, TimeoutError) as exc:
            raise RemoteConflict(str(exc)) from exc
        self._log("remote.result_accepted", self.actor(worker), task_id, {
            "status": status, "result_sha256": payload.get("result_sha256")})
        return {"task_id": task_id, "status": task.status.value}

    # ------------------------------------------------------------------ control
    def _release(self, worker: Worker, note: str, event: str) -> int:
        return self.orchestrator.release_worker_tasks(
            worker.worker_id, note, event, actor="jarvis-core")

    def revoke(self, worker_id: str, actor: str) -> dict[str, Any]:
        if not self.registry.revoke(worker_id, actor):
            raise KeyError("Active worker not found")
        worker = self.registry.get(worker_id)
        assert worker is not None
        released = self._release(
            worker, "Worker was revoked; its lease was released.", "task.worker_revoked")
        self._log("remote.worker_revoked", actor, worker_id, {"released_tasks": released})
        return {"revoked": True, "released_tasks": released}

    def emergency_stop(self) -> int:
        """Release every remote lease now; workers learn of the stop at their next call."""
        released = sum(
            self._release(w, "Emergency stop released the remote lease.", "task.remote_stopped")
            for w in self.registry.active())
        self._log("remote.emergency_stop", "emergency-stop", "remote-workers",
                  {"released_tasks": released})
        return released

    def describe(self) -> list[dict[str, Any]]:
        return [{
            "worker_id": w.worker_id, "region": w.region,
            "state": self.registry.state(w, self.stale_seconds),
            "registered_by": w.registered_by, "registered_at": int(w.registered_at),
            "last_seen_at": int(w.last_seen_at) if w.last_seen_at else None,
            "cert_sha256": w.cert_sha256,
        } for w in self.registry.list()]
