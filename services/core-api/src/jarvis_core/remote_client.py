"""Reference remote-worker client: mutual TLS, verified jobs, signed results.

It implements the wire protocol only. What a worker actually executes is supplied by the
`handler` callback; the default deployment ships none, so remote workers are a protocol and
trust layer today, not a second tool runtime.
"""
import hashlib
import json
import ssl
import time
from collections.abc import Callable
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from jarvis_core import envelopes


def client_ssl_context(ca_path: str, cert_path: str | None = None,
                       key_path: str | None = None) -> ssl.SSLContext:
    """TLS 1.2+ context that trusts only our CA and presents the worker certificate."""
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=ca_path)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if cert_path and key_path:
        context.load_cert_chain(cert_path, key_path)
    return context


class StopRequested(RuntimeError):
    """The core signalled an emergency stop: abandon work."""


class RemoteWorkerClient:
    def __init__(
        self, base_url: str, worker_id: str, signing_key: Ed25519PrivateKey,
        ca_path: str, cert_path: str, key_path: str, core_public_key: str,
        timeout: float = 10.0,
    ) -> None:
        self.worker_id = worker_id
        self._key = signing_key
        self._core_public = envelopes.load_public_key(core_public_key)
        self._http = httpx.Client(
            base_url=base_url, verify=client_ssl_context(ca_path, cert_path, key_path),
            timeout=timeout)

    def close(self) -> None:
        self._http.close()

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = self._http.post(path, json=body)
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data

    def claim(self, lease_seconds: int = 30) -> dict[str, Any] | None:
        """Return the verified job payload, None when idle; raise on a stop signal."""
        reply = self._post("/v1/remote/claim", {"lease_seconds": lease_seconds})
        if reply.get("stop"):
            raise StopRequested(reply.get("reason", "stop"))
        if reply.get("job") is None:
            return None
        payload = envelopes.verify(reply["job"], self._core_public, "job")
        if payload.get("worker_id") != self.worker_id:
            raise envelopes.EnvelopeError("Job was issued to a different worker")
        return payload

    def heartbeat(self, task_id: str, lease_seconds: int = 30) -> float | None:
        reply = self._post(f"/v1/remote/tasks/{task_id}/heartbeat",
                           {"lease_seconds": lease_seconds})
        if reply.get("stop"):
            raise StopRequested(reply.get("reason", "stop"))
        lease = reply.get("lease_expires_at")
        return float(lease) if lease is not None else None

    def result_envelope(self, job: dict[str, Any], status: str, result: Any = None,
                        error_code: str | None = None) -> dict[str, Any]:
        encoded = json.dumps(result, sort_keys=True, default=str).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        return envelopes.sign({
            "task_id": job["task_id"], "worker_id": self.worker_id, "nonce": job["nonce"],
            "status": status, "error_code": error_code, "result_sha256": digest,
            "completed_at": time.time(),
        }, self._key, "result")

    def report(self, job: dict[str, Any], status: str, result: Any = None,
               error_code: str | None = None) -> dict[str, Any]:
        envelope = self.result_envelope(job, status, result, error_code)
        return self._post(f"/v1/remote/tasks/{job['task_id']}/result", envelope)

    def run_once(self, handler: Callable[[dict[str, Any]], Any],
                 lease_seconds: int = 30) -> dict[str, Any] | None:
        job = self.claim(lease_seconds)
        if job is None:
            return None
        try:
            output = handler(job)
        except StopRequested:
            raise
        except Exception as exc:  # report the failure; never leak the exception text
            return self.report(job, "failed", error_code=type(exc).__name__)
        return self.report(job, "succeeded", output)
