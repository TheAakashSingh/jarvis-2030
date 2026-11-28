"""Evidence endpoints: authenticated, tamper-evident and served only as inert content."""
import pytest
from auth_helpers import API_HEADERS, API_PRINCIPAL
from fastapi.testclient import TestClient

from jarvis_core import main
from jarvis_core.evidence import EvidenceStore
from jarvis_core.main import app

api = TestClient(app, headers=API_HEADERS)
anonymous = TestClient(app)


@pytest.fixture
def sealed(tmp_path, monkeypatch):
    store = EvidenceStore(tmp_path / "evidence")
    monkeypatch.setattr(main, "evidence_store", store)
    evidence_id, directory = store.create()
    (directory / "page.json").write_text('{"text": "<script>alert(1)</script>"}')
    (directory / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (directory / "page.html").write_text("<html><script>alert(1)</script></html>")
    store.seal(evidence_id, {"kind": "browser.read", "summary": "read https://example.com"})
    return store, evidence_id, directory


def test_evidence_requires_authentication(sealed):
    _, evidence_id, _ = sealed
    for path in ("/v1/evidence", f"/v1/evidence/{evidence_id}",
                 f"/v1/evidence/{evidence_id}/files/page.json", "/v1/sandbox/status"):
        assert anonymous.get(path).status_code == 401


def test_list_and_manifest_report_integrity(sealed):
    _, evidence_id, directory = sealed
    listing = api.get("/v1/evidence").json()["items"]
    assert listing[0]["id"] == evidence_id and listing[0]["kind"] == "browser.read"
    manifest = api.get(f"/v1/evidence/{evidence_id}").json()
    assert manifest["verified"] is True and len(manifest["files"]) == 3
    (directory / "page.json").write_text("tampered")
    assert api.get(f"/v1/evidence/{evidence_id}").json()["verified"] is False


def test_files_are_served_as_inert_content_and_audited(sealed):
    _, evidence_id, _ = sealed
    text = api.get(f"/v1/evidence/{evidence_id}/files/page.html")
    assert text.status_code == 200
    assert text.headers["content-type"].startswith("text/plain")  # never rendered as a page
    assert text.headers["content-disposition"] == "attachment"
    assert text.headers["x-content-type-options"] == "nosniff"
    image = api.get(f"/v1/evidence/{evidence_id}/files/shot.png")
    assert image.headers["content-type"] == "image/png"
    events = api.get("/v1/audit/events?event_type=evidence.read").json()["items"]
    assert any(e["subject"] == evidence_id and e["actor"] == API_PRINCIPAL for e in events)


@pytest.mark.parametrize("name", ["../manifest.json", "manifest.json", "nope.txt",
                                  "..%2f..%2fetc%2fpasswd"])
def test_unknown_or_unsafe_file_names_are_not_found(sealed, name):
    _, evidence_id, _ = sealed
    assert api.get(f"/v1/evidence/{evidence_id}/files/{name}").status_code == 404


def test_unknown_or_malformed_ids_are_not_found(sealed):
    for bad in ("0" * 32, "not-an-id", "..", "A" * 32):
        assert api.get(f"/v1/evidence/{bad}").status_code == 404


def test_settings_and_sandbox_status_report_configuration_without_secrets():
    body = api.get("/v1/settings").json()["sandbox"]
    assert body["enabled"] is False and body["browser_allowed_domains"] == []
    status = api.get("/v1/sandbox/status").json()
    assert status["enabled"] is False and status["docker_available"] is False
