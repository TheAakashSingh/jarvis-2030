"""Concurrency/load smoke tests and the signed-release pipeline."""
import importlib.util
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from auth_helpers import API_HEADERS
from fastapi.testclient import TestClient

from jarvis_core.audit import AuditLog
from jarvis_core.main import app
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.schemas import TaskRecord

ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_threads(count, target):
    threads = [threading.Thread(target=target, args=(n,)) for n in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def test_concurrent_workers_never_double_claim_a_task(tmp_path):
    orchestrator = TaskOrchestrator(str(tmp_path / "t.db"))
    ids = {orchestrator.accept(TaskRecord(goal=f"task {n}"), actor="t").id for n in range(40)}
    claimed, errors = [], []

    def claim(worker):
        while True:
            try:
                task = orchestrator.claim_next(f"w{worker}", 30)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
                return
            if task is None:
                return
            claimed.append(task.id)

    run_threads(8, claim)
    assert not errors
    assert len(claimed) == len(set(claimed)) == 40 and set(claimed) == ids


def test_concurrent_audit_appends_keep_the_chain_valid(tmp_path):
    audit = AuditLog(str(tmp_path / "a.db"))
    run_threads(8, lambda n: [audit.append("load", f"w{n}", str(i), {"i": i}) for i in range(25)])
    report = audit.verify()
    assert report["valid"] and report["events_checked"] == 200


def test_api_survives_a_concurrent_burst_without_5xx():
    client = TestClient(app, headers=API_HEADERS)
    statuses = []

    def hit(n):
        for path in ("/health", "/v1/tasks?limit=5", "/metrics"):
            statuses.append(client.get(path).status_code)

    run_threads(8, hit)
    assert len(statuses) == 24 and max(statuses) < 500


def test_load_script_reports_errors_and_latency(monkeypatch, capsys):
    module = load_script("load_test")

    def fake_worker(base, token, count, latencies, errors):
        latencies.extend([0.01] * count)

    monkeypatch.setattr(module, "worker", fake_worker)
    assert module.main(["http://x", "--token", "t", "--clients", "2", "--requests", "10"]) == 0
    assert "p95=" in capsys.readouterr().out

    def failing(base, token, count, latencies, errors):
        latencies.append(0.01)
        errors.append("503")

    monkeypatch.setattr(module, "worker", failing)
    assert module.main(["http://x", "--token", "t", "--clients", "1", "--requests", "1"]) == 1


def test_sbom_is_valid_cyclonedx_with_purls(tmp_path):
    out = tmp_path / "sbom.json"
    subprocess.run([sys.executable, str(ROOT / "scripts/sbom.py"), str(out)], check=True,
                   capture_output=True)
    document = json.loads(out.read_text())
    assert document["bomFormat"] == "CycloneDX" and document["specVersion"] == "1.5"
    names = {c["name"].lower() for c in document["components"]}
    assert {"fastapi", "cryptography"} <= names
    assert all(c["purl"].startswith("pkg:pypi/") for c in document["components"])


@pytest.fixture
def signed_release(tmp_path):
    key = tmp_path / "release_key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'release@jarvis namespaces="jarvis-release" {key}.pub'.replace(
        f"{key}.pub", Path(f"{key}.pub").read_text().strip()))
    out = tmp_path / "release"
    out.mkdir()
    (out / "jarvis.whl").write_bytes(b"wheel bytes")
    (out / "sbom.cdx.json").write_text("{}")
    module = load_script("release")
    sums = module.write_sums(out)
    subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", "jarvis-release", str(sums)],
                   check=True, capture_output=True)
    return module, out, str(signers)


def test_signed_release_verifies_and_detects_tampering(signed_release):
    module, out, signers = signed_release
    assert module.verify(out, signers) == []
    (out / "jarvis.whl").write_bytes(b"evil wheel")
    assert any("hash mismatch" in p for p in module.verify(out, signers))


def test_release_verification_rejects_unlisted_files_and_bad_signatures(signed_release, tmp_path):
    module, out, signers = signed_release
    (out / "extra.bin").write_bytes(b"x")
    assert any("unlisted" in p for p in module.verify(out, signers))
    (out / "extra.bin").unlink()
    (out / "SHA256SUMS").write_text((out / "SHA256SUMS").read_text() + "\n")
    assert "signature does not verify" in module.verify(out, signers)
    stranger = tmp_path / "stranger"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(stranger)], check=True)
    other = tmp_path / "other_signers"
    other.write_text("release@jarvis " + Path(f"{stranger}.pub").read_text())
    assert "signature does not verify" in module.verify(out, str(other))
