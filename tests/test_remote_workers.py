"""Remote workers over real mutual TLS: identity, signed envelopes, leases and revocation."""
import datetime as dt
import socket
import sqlite3
import time

import httpx
import pytest
from auth_helpers import ADMIN_HEADERS, API_HEADERS
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from jarvis_core import envelopes, main
from jarvis_core.audit import AuditLog
from jarvis_core.config import Settings
from jarvis_core.main import app
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.pki import DevCA, fingerprint_pem
from jarvis_core.remote_api import RemoteServer, build_remote_app
from jarvis_core.remote_client import RemoteWorkerClient, StopRequested, client_ssl_context
from jarvis_core.remote_workers import RemoteDispatcher, WorkerRegistry
from jarvis_core.schemas import TaskRecord, TaskStatus


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Rig:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.stop_flag = False
        self.audit = AuditLog(str(tmp_path / "audit.db"))
        self.orchestrator = TaskOrchestrator(str(tmp_path / "tasks.db"), self.audit)
        self.registry = WorkerRegistry(tmp_path / "workers.db")
        self.core_key = Ed25519PrivateKey.generate()
        self.dispatcher = RemoteDispatcher(
            self.orchestrator, self.registry, self.core_key, self.audit,
            emergency_stopped=lambda: self.stop_flag)
        self.ca = DevCA(tmp_path / "pki")
        server = self.ca.issue_server()
        self.port = free_port()
        self.server = RemoteServer(
            build_remote_app(self.dispatcher), "127.0.0.1", self.port,
            str(server.cert_path), str(server.key_path), str(self.ca.cert_path))
        self.server.start()
        self.clients = []

    def url(self):
        return f"https://localhost:{self.port}"

    def issue(self, worker_id, **kwargs):
        return self.ca.issue_worker(worker_id, **kwargs)

    def worker(self, worker_id, region="eu", enroll=True, **issue_kwargs):
        issued = self.issue(worker_id, **issue_kwargs)
        key = Ed25519PrivateKey.generate()
        if enroll:
            self.registry.register(worker_id, region, issued.fingerprint,
                                   envelopes.public_key_b64(key), "admin")
        client = RemoteWorkerClient(
            self.url(), worker_id, key, str(self.ca.cert_path), str(issued.cert_path),
            str(issued.key_path), envelopes.public_key_b64(self.core_key))
        self.clients.append(client)
        return client

    def task(self, goal="check the build", constraints=None):
        return self.orchestrator.accept(
            TaskRecord(goal=goal, constraints=constraints or []), actor="tester")

    def expire_lease(self, task_id):
        past = (dt.datetime.now(dt.UTC) - dt.timedelta(seconds=30)).isoformat()
        with sqlite3.connect(self.tmp / "tasks.db") as connection:
            connection.execute("UPDATE tasks SET lease_expires_at=? WHERE id=?",
                               (past, str(task_id)))

    def close(self):
        for client in self.clients:
            client.close()
        self.server.stop()


@pytest.fixture
def rig(tmp_path):
    rig = Rig(tmp_path)
    yield rig
    rig.close()


def audit_types(rig):
    return {e["event_type"] for e in rig.audit.events(limit=500)}


# ------------------------------------------------------------------ happy path
def test_a_worker_claims_heartbeats_and_returns_a_signed_result(rig):
    worker = rig.worker("w-eu-1")
    task = rig.task()
    job = worker.claim(30)
    assert job["task_id"] == str(task.id) and job["goal"] == "check the build"
    assert job["worker_id"] == "w-eu-1" and job["region"] == "eu"
    assert worker.heartbeat(job["task_id"], 60) > time.time() + 30
    outcome = worker.report(job, "succeeded", {"checked": True})
    assert outcome["status"] == "succeeded"
    assert rig.orchestrator.get(task.id).status == TaskStatus.SUCCEEDED
    assert {"remote.job_issued", "remote.result_accepted"} <= audit_types(rig)
    assert worker.claim(30) is None  # idle


def test_run_once_reports_handler_failure_without_leaking_the_message(rig):
    worker = rig.worker("w-eu-1")
    task = rig.task()

    def boom(job):
        raise RuntimeError("secret detail")

    assert worker.run_once(boom)["status"] == "failed"
    assert rig.orchestrator.get(task.id).status == TaskStatus.FAILED
    assert "secret detail" not in str(rig.audit.events(limit=500))
    assert worker.run_once(lambda job: None) is None


# ------------------------------------------------------------------ transport identity
def test_connections_without_a_trusted_client_certificate_are_refused(rig):
    rig.worker("w-eu-1")
    no_cert = httpx.Client(base_url=rig.url(), timeout=5,
                           verify=client_ssl_context(str(rig.ca.cert_path)))
    with pytest.raises(httpx.TransportError), no_cert:
        no_cert.get("/v1/remote/core-key")

    rogue = DevCA(rig.tmp / "rogue-pki", "Rogue CA").issue_worker("w-eu-1")
    forged = httpx.Client(base_url=rig.url(), timeout=5, verify=client_ssl_context(
        str(rig.ca.cert_path), str(rogue.cert_path), str(rogue.key_path)))
    with pytest.raises(httpx.TransportError), forged:
        forged.get("/v1/remote/core-key")


def test_an_expired_client_certificate_is_refused(rig):
    old = dt.datetime.now(dt.UTC) - dt.timedelta(days=3)
    worker = rig.worker("w-old", not_before=old)
    with pytest.raises(httpx.TransportError):
        worker.claim()


def test_the_server_certificate_is_verified_by_the_worker(rig):
    other_ca = DevCA(rig.tmp / "other-pki", "Other CA")
    issued = rig.issue("w-eu-1")
    client = httpx.Client(base_url=rig.url(), timeout=5, verify=client_ssl_context(
        str(other_ca.cert_path), str(issued.cert_path), str(issued.key_path)))
    with pytest.raises(httpx.TransportError), client:
        client.get("/v1/remote/core-key")


def test_a_valid_certificate_that_was_never_enrolled_gets_nothing(rig):
    worker = rig.worker("w-stranger", enroll=False)
    rig.task()
    with pytest.raises(httpx.HTTPStatusError) as raised:
        worker.claim()
    assert raised.value.response.status_code == 403
    assert "remote.denied" in audit_types(rig)
    assert rig.orchestrator.list(limit=5)[0].status != TaskStatus.RUNNING


def test_a_peer_fingerprint_header_cannot_impersonate_a_worker(rig):
    rig.worker("w-eu-1")
    stranger = rig.worker("w-stranger", enroll=False)
    enrolled = rig.registry.get("w-eu-1")
    reply = stranger._http.get("/v1/remote/core-key",
                               headers={"X-Peer-Cert": enrolled.cert_sha256,
                                        "X-Forwarded-Client-Cert": enrolled.cert_sha256})
    assert reply.status_code == 403


# ------------------------------------------------------------------ signed envelopes
def test_job_envelopes_are_checked_by_the_worker(rig):
    rig.worker("w-eu-1")
    rig.task()
    other = rig.worker("w-eu-2")
    reply = other._post("/v1/remote/claim", {"lease_seconds": 30})
    envelope = reply["job"]
    assert envelopes.verify(envelope, envelopes.load_public_key(
        envelopes.public_key_b64(rig.core_key)), "job")["worker_id"] == "w-eu-2"
    tampered = {"payload": {**envelope["payload"], "goal": "rm -rf /"},
                "signature": envelope["signature"]}
    with pytest.raises(envelopes.EnvelopeError):
        envelopes.verify(tampered, rig.core_key.public_key(), "job")
    with pytest.raises(envelopes.EnvelopeError):
        envelopes.verify(envelope, Ed25519PrivateKey.generate().public_key(), "job")
    with pytest.raises(envelopes.EnvelopeError):
        envelopes.verify(envelope, rig.core_key.public_key(), "result")
    with pytest.raises(envelopes.EnvelopeError, match="expired"):
        envelopes.verify(envelope, rig.core_key.public_key(), "job", now=time.time() + 3600)


def test_a_job_issued_to_another_worker_is_rejected_by_the_client(rig):
    worker = rig.worker("w-eu-1")
    rig.task()
    real = worker._post
    forged = envelopes.sign({"task_id": "x", "worker_id": "someone-else", "nonce": "n"},
                            rig.core_key, "job")
    worker._post = lambda path, body: {"stop": False, "job": forged}
    with pytest.raises(envelopes.EnvelopeError, match="different worker"):
        worker.claim()
    worker._post = real


def test_forged_and_tampered_results_are_refused_and_the_task_stays_leased(rig):
    worker = rig.worker("w-eu-1")
    task = rig.task()
    job = worker.claim(30)
    good = worker.result_envelope(job, "succeeded", {"ok": 1})

    flipped = {"payload": {**good["payload"], "status": "failed"}, "signature": good["signature"]}
    wrong_key = envelopes.sign(good["payload"], Ed25519PrivateKey.generate(), "result")
    for bad in (flipped, wrong_key):
        reply = worker._http.post(f"/v1/remote/tasks/{task.id}/result", json=bad)
        assert reply.status_code == 403
    assert rig.orchestrator.get(task.id).status == TaskStatus.RUNNING
    assert "remote.bad_signature" in audit_types(rig)

    assert worker._http.post(f"/v1/remote/tasks/{task.id}/result", json=good).status_code == 200


def test_results_cannot_be_replayed_or_applied_to_another_task(rig):
    worker = rig.worker("w-eu-1")
    first, second = rig.task("one"), rig.task("two")
    job = worker.claim(30)
    assert job["task_id"] == str(first.id)
    envelope = worker.result_envelope(job, "succeeded", None)

    wrong_path = worker._http.post(f"/v1/remote/tasks/{second.id}/result", json=envelope)
    assert wrong_path.status_code == 422
    accepted = worker._http.post(f"/v1/remote/tasks/{first.id}/result", json=envelope)
    assert accepted.status_code == 200
    replay = worker._http.post(f"/v1/remote/tasks/{first.id}/result", json=envelope)
    assert replay.status_code == 409
    assert "remote.replay_rejected" in audit_types(rig)
    assert rig.orchestrator.get(second.id).status != TaskStatus.SUCCEEDED


def test_one_worker_cannot_submit_another_workers_result(rig):
    alpha, beta = rig.worker("w-alpha"), rig.worker("w-beta")
    task = rig.task()
    job = alpha.claim(30)
    stolen = alpha.result_envelope(job, "succeeded", None)
    reply = beta._http.post(f"/v1/remote/tasks/{task.id}/result", json=stolen)
    assert reply.status_code == 403  # signed by alpha's key, presented over beta's identity
    assert rig.orchestrator.get(task.id).status == TaskStatus.RUNNING


def test_oversized_and_malformed_bodies_are_rejected(rig):
    worker = rig.worker("w-eu-1")
    big = {"payload": {"task_id": "x", "pad": "a" * 40_000}, "signature": "s"}
    oversized = worker._http.post(f"/v1/remote/tasks/{rig.task().id}/result", json=big)
    assert oversized.status_code == 413
    assert worker._http.post("/v1/remote/claim", json={"lease_seconds": 1}).status_code == 422


# ------------------------------------------------------------------ leases and loss
def test_an_expired_lease_rejects_heartbeats_and_results(rig):
    worker = rig.worker("w-eu-1")
    task = rig.task()
    job = worker.claim(30)
    rig.expire_lease(task.id)
    with pytest.raises(httpx.HTTPStatusError) as raised:
        worker.heartbeat(job["task_id"])
    assert raised.value.response.status_code == 409
    with pytest.raises(httpx.HTTPStatusError) as raised:
        worker.report(job, "succeeded", None)
    assert raised.value.response.status_code == 409
    assert rig.orchestrator.get(task.id).status == TaskStatus.RUNNING  # reclaimable, not done


def test_worker_loss_hands_the_job_to_another_worker_and_blocks_the_old_result(rig):
    lost, backup = rig.worker("w-lost"), rig.worker("w-backup")
    task = rig.task()
    stale_job = lost.claim(30)
    rig.expire_lease(task.id)  # the worker goes silent

    taken = backup.claim(30)
    assert taken["task_id"] == str(task.id) and taken["nonce"] != stale_job["nonce"]
    assert rig.orchestrator.get(task.id).recoveries == 1
    assert "task.recovered" in {e["event_type"] for e in rig.audit.events(limit=500)}

    with pytest.raises(httpx.HTTPStatusError) as raised:  # the old worker wakes up late
        lost.report(stale_job, "succeeded", None)
    assert raised.value.response.status_code == 409
    assert backup.report(taken, "succeeded", None)["status"] == "succeeded"

    rig.dispatcher.stale_seconds = 0.0
    time.sleep(0.05)
    states = {w["worker_id"]: w["state"] for w in rig.dispatcher.describe()}
    assert states["w-lost"] == "lost"


def test_a_task_that_keeps_losing_workers_is_dead_lettered(rig):
    worker = rig.worker("w-flaky")
    task = rig.task()
    for _ in range(5):
        job = worker.claim(30)
        if job is None:
            break
        rig.expire_lease(task.id)
    assert rig.orchestrator.get(task.id).status == TaskStatus.REQUIRES_ATTENTION


# ------------------------------------------------------------------ revocation
def test_revoking_a_worker_releases_its_lease_and_locks_it_out(rig):
    revoked, other = rig.worker("w-revoked"), rig.worker("w-other")
    task = rig.task()
    job = revoked.claim(30)
    assert rig.dispatcher.revoke("w-revoked", "admin") == {"revoked": True, "released_tasks": 1}
    assert rig.orchestrator.get(task.id).status == TaskStatus.READY

    for call in (lambda: revoked.heartbeat(job["task_id"]), lambda: revoked.claim(),
                 lambda: revoked.report(job, "succeeded", None)):
        with pytest.raises(httpx.HTTPStatusError) as raised:
            call()
        assert raised.value.response.status_code == 403
    assert other.claim(30)["task_id"] == str(task.id)
    assert {"remote.worker_revoked", "remote.denied"} <= audit_types(rig)
    with pytest.raises(KeyError):
        rig.dispatcher.revoke("w-revoked", "admin")  # already revoked


# ------------------------------------------------------------------ routing
def test_tasks_are_routed_by_region(rig):
    eu, us = rig.worker("w-eu", region="eu"), rig.worker("w-us", region="us")
    pinned = rig.task("eu only", constraints=["region:eu"])
    assert us.claim(30) is None
    assert eu.claim(30)["task_id"] == str(pinned.id)
    free = rig.task("anywhere")
    assert us.claim(30)["task_id"] == str(free.id)


def test_local_claims_ignore_region_routing(rig):
    pinned = rig.task("eu only", constraints=["region:eu"])
    assert rig.orchestrator.claim_next("local-worker").id == pinned.id


# ------------------------------------------------------------------ emergency stop
def test_emergency_stop_reaches_remote_workers(rig):
    worker = rig.worker("w-eu-1")
    task = rig.task()
    job = worker.claim(30)
    rig.stop_flag = True
    assert rig.dispatcher.emergency_stop() == 1
    assert rig.orchestrator.get(task.id).status == TaskStatus.READY
    with pytest.raises(StopRequested):
        worker.heartbeat(job["task_id"])
    with pytest.raises(StopRequested):
        worker.claim()
    assert rig.orchestrator.get(task.id).status == TaskStatus.READY  # nothing was dispatched
    rig.stop_flag = False
    assert worker.claim(30)["task_id"] == str(task.id)


# ------------------------------------------------------------------ unit pieces
def test_registry_validates_and_prevents_duplicates(tmp_path):
    registry = WorkerRegistry(tmp_path / "w.db")
    public = envelopes.public_key_b64(Ed25519PrivateKey.generate())
    digest = "a" * 64
    for args in [("bad id", "eu", digest, public), ("w", "EU", digest, public),
                 ("w", "eu", "xyz", public), ("w", "eu", digest, "not-a-key")]:
        with pytest.raises(ValueError):
            registry.register(*args, "admin")
    registry.register("w", "eu", digest, public, "admin")
    with pytest.raises(ValueError, match="already enrolled"):
        registry.register("w", "eu", "b" * 64, public, "admin")
    with pytest.raises(ValueError, match="already enrolled"):
        registry.register("w2", "eu", digest, public, "admin")


def test_signing_key_file_is_private_and_stable(tmp_path):
    path = tmp_path / "keys" / "core.key"
    first = envelopes.load_or_create_private_key(path)
    assert path.stat().st_mode & 0o777 == 0o600
    again = envelopes.load_or_create_private_key(path)
    assert envelopes.public_key_b64(first) == envelopes.public_key_b64(again)
    path.chmod(0o644)
    with pytest.raises(envelopes.EnvelopeError, match="chmod 600"):
        envelopes.load_or_create_private_key(path)


def test_dev_ca_issues_verifiable_fingerprints(tmp_path):
    ca = DevCA(tmp_path / "pki")
    issued = ca.issue_worker("w1")
    assert fingerprint_pem(issued.cert_path.read_bytes()) == issued.fingerprint
    assert issued.key_path.stat().st_mode & 0o777 == 0o600


def test_remote_settings_require_tls_material():
    with pytest.raises(ValueError, match="REMOTE_TLS"):
        Settings(api_token="t" * 40, remote_workers_enabled=True)
    Settings(api_token="t" * 40, remote_workers_enabled=True, remote_tls_cert="c",
             remote_tls_key="k", remote_client_ca="a")


# ------------------------------------------------------------------ admin API
api = TestClient(app, headers=API_HEADERS)
admin = TestClient(app, headers=ADMIN_HEADERS)


def test_remote_admin_endpoints(rig, monkeypatch):
    monkeypatch.setattr(main, "remote_dispatcher", rig.dispatcher)
    issued = rig.issue("w-api")
    body = {"worker_id": "w-api", "region": "eu", "cert_sha256": issued.fingerprint,
            "public_key": envelopes.public_key_b64(Ed25519PrivateKey.generate())}
    assert api.post("/v1/remote/workers", json=body).status_code == 403
    assert admin.post("/v1/remote/workers", json=body).status_code == 201
    assert admin.post("/v1/remote/workers", json=body).status_code == 422
    listing = api.get("/v1/remote/workers").json()
    assert listing["enabled"] is True and listing["workers"][0]["worker_id"] == "w-api"
    assert listing["core_public_key"] == rig.dispatcher.public_key
    assert api.delete("/v1/remote/workers/w-api").status_code == 403
    assert admin.delete("/v1/remote/workers/w-api").json()["revoked"] is True
    assert admin.delete("/v1/remote/workers/w-api").status_code == 404
    assert api.get("/v1/remote/workers").json()["workers"][0]["state"] == "revoked"


def test_remote_endpoints_when_disabled():
    assert api.get("/v1/remote/workers").json() == {"enabled": False, "workers": []}
    assert admin.post("/v1/remote/workers", json={
        "worker_id": "w", "region": "eu", "cert_sha256": "a" * 64,
        "public_key": "x"}).status_code == 403
