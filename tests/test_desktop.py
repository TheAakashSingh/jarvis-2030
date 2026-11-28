"""Desktop control: approval AND an active admin grant are both required."""
import os
import shutil
import struct
import zlib

import pytest
from auth_helpers import ADMIN_HEADERS, API_HEADERS
from fastapi.testclient import TestClient

from jarvis_core import main
from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import build_core_registry
from jarvis_core.desktop import (
    DesktopController,
    DesktopDenied,
    DesktopUnavailable,
    LinuxBackend,
    install_desktop_tools,
    png_size,
)
from jarvis_core.evidence import EvidenceStore
from jarvis_core.main import app
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.security import ActionProposal, PermissionTier


def make_png(width=80, height=60):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class FakeBackend:
    def __init__(self):
        self.calls = []

    def status(self):
        return {"backend": "fake"}

    def screenshot(self):
        self.calls.append(("screenshot",))
        return make_png()

    def screen_size(self):
        return 80, 60

    def click(self, x, y, button):
        self.calls.append(("click", x, y, button))

    def type_text(self, text):
        self.calls.append(("type", text))

    def key(self, combo):
        self.calls.append(("key", combo))


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def rig(tmp_path):
    clock = Clock()
    audit = AuditLog(str(tmp_path / "audit.db"))
    backend = FakeBackend()
    controller = DesktopController(
        backend, audit, EvidenceStore(tmp_path / "evidence"),
        max_grant_seconds=900, max_actions_per_minute=5, clock=clock)
    approvals = ApprovalStore(str(tmp_path / "approvals.db"))
    registry = build_core_registry(
        SQLiteMemoryStore(str(tmp_path / "memory.db")), audit, approvals,
        str(tmp_path / "STOP"), extensions=[lambda r: install_desktop_tools(r, controller)])
    return controller, registry, approvals, backend, audit, clock


def approve(registry, approvals, name, arguments):
    spec = registry._tools[name]
    action = ActionProposal(tool_name=name, tier=spec.tier, target="jarvis-local-runtime",
                            rationale="Invocation requested through the JARVIS capability registry",
                            arguments=arguments)
    return approvals.issue(action, "admin").id


def run(rig, name, arguments):
    controller, registry, approvals, *_ = rig
    return registry.invoke(name, arguments, approve(registry, approvals, name, arguments))


def test_tools_are_privileged_or_critical(rig):
    _, registry, *_ = rig
    tiers = {t["name"]: t["permission_tier"] for t in registry.describe()
             if t["name"].startswith("desktop.")}
    assert tiers == {"desktop.screenshot": "T3", "desktop.click": "T3",
                     "desktop.type": "T4", "desktop.key": "T4"}


def test_no_approval_means_no_action_even_with_a_grant(rig):
    controller, registry, _, backend, *_ = rig
    controller.grant("admin", ["screen", "input"], 60, "testing")
    for name, args in [("desktop.screenshot", {}), ("desktop.click", {"x": 1, "y": 1})]:
        with pytest.raises(PermissionError):
            registry.invoke(name, args)
    assert backend.calls == []


def test_approval_without_a_grant_is_denied_and_audited(rig):
    _, _, _, backend, audit, _ = rig
    with pytest.raises(DesktopDenied):
        run(rig, "desktop.click", {"x": 1, "y": 1})
    assert backend.calls == []
    assert [e for e in audit.events(limit=100) if e["event_type"] == "desktop.denied"]


def test_wrong_scope_is_denied(rig):
    controller, *_ = rig
    controller.grant("admin", ["screen"], 60, "look only")
    with pytest.raises(DesktopDenied):
        run(rig, "desktop.type", {"text": "hello"})


def test_screenshot_is_sealed_evidence_not_inline_data(rig):
    controller, _, _, backend, audit, _ = rig
    controller.grant("admin", ["screen"], 60, "debugging a dialog")
    result = run(rig, "desktop.screenshot", {})["result"]
    assert (result["width"], result["height"]) == (80, 60)
    assert "png" not in str(result).lower().replace("screenshot.png", "")
    assert controller.evidence.verify(result["evidence_id"]) is True
    assert (controller.evidence.file_path(result["evidence_id"], "screenshot.png")).is_file()
    assert any(e["event_type"] == "desktop.action" for e in audit.events(limit=100))


def test_input_actions_validate_arguments(rig):
    controller, _, _, backend, *_ = rig
    controller.grant("admin", ["input"], 60, "typing a note")
    assert run(rig, "desktop.click", {"x": 10, "y": 20, "button": "right"})["result"]["clicked"]
    assert run(rig, "desktop.key", {"combo": "ctrl+s"})["result"] == {"pressed": "ctrl+s"}
    assert run(rig, "desktop.type", {"text": "hello\nworld"})["result"]["typed_characters"] == 11
    assert backend.calls == [("click", 10, 20, "right"), ("key", "ctrl+s"),
                             ("type", "hello\nworld")]
    bad = [("desktop.click", {"x": 80, "y": 0}), ("desktop.click", {"x": -1, "y": 0}),
           ("desktop.click", {"x": 1, "y": 1, "button": "side"}),
           ("desktop.click", {"x": 1, "y": 1, "extra": 1}),
           ("desktop.key", {"combo": "ctrl+alt+Delete"}), ("desktop.key", {"combo": "ctrl+$(x)"}),
           ("desktop.type", {"text": ""}), ("desktop.type", {"text": "a" * 501}),
           ("desktop.type", {"text": "bad\x1b[2J"})]
    for name, args in bad:
        with pytest.raises(ValueError):
            run(rig, name, args)
    assert len(backend.calls) == 3


def test_typed_text_is_never_audited(rig):
    controller, _, _, _, audit, _ = rig
    controller.grant("admin", ["input"], 60, "typing")
    run(rig, "desktop.type", {"text": "hunter2-secret"})
    assert "hunter2" not in str(audit.events(limit=200))


def test_grants_expire(rig):
    controller, *_, backend, audit, clock = rig
    controller.grant("admin", ["input"], 30, "short")
    clock.now += 31
    assert controller.active() == [] and controller.status()["indicator"] is False
    with pytest.raises(DesktopDenied):
        run(rig, "desktop.click", {"x": 1, "y": 1})
    assert any(e["event_type"] == "desktop.grant_expired" for e in audit.events(limit=100))


def test_revocation_takes_effect_immediately(rig):
    controller, *_ = rig
    grant = controller.grant("admin", ["input"], 60, "x")
    run(rig, "desktop.click", {"x": 1, "y": 1})
    assert controller.revoke(grant["id"], "admin") is True
    assert controller.revoke(grant["id"], "admin") is False
    with pytest.raises(DesktopDenied):
        run(rig, "desktop.click", {"x": 1, "y": 1})


def test_emergency_stop_revokes_every_grant(rig):
    controller, registry, *_ = rig
    controller.grant("admin", ["screen"], 60, "a")
    controller.grant("admin", ["input"], 60, "b")
    registry.set_emergency_stop(True, "admin", "panic")
    assert controller.active() == []
    registry.set_emergency_stop(False, "admin", "clear")
    with pytest.raises(DesktopDenied):  # releasing the stop does not bring grants back
        run(rig, "desktop.click", {"x": 1, "y": 1})


def test_rate_limit_per_grant(rig):
    controller, *_, clock = rig
    controller.grant("admin", ["input"], 600, "busy")
    for _ in range(5):
        run(rig, "desktop.key", {"combo": "Return"})
    with pytest.raises(DesktopDenied):
        run(rig, "desktop.key", {"combo": "Return"})
    clock.now += 61
    run(rig, "desktop.key", {"combo": "Return"})


def test_grant_validation_limits(rig):
    controller, *_ = rig
    for scopes, seconds, reason in [([], 10, "r"), (["root"], 10, "r"), (["input"], 0, "r"),
                                    (["input"], 901, "r"), (["input"], 10, " ")]:
        with pytest.raises(ValueError):
            controller.grant("admin", scopes, seconds, reason)
    for _ in range(3):
        controller.grant("admin", ["input"], 10, "ok")
    with pytest.raises(ValueError, match="too many"):
        controller.grant("admin", ["input"], 10, "ok")


def test_png_size_rejects_garbage():
    with pytest.raises(DesktopUnavailable):
        png_size(b"not a png at all, definitely not")


# ------------------------------------------------------------------ API
api = TestClient(app, headers=API_HEADERS)
admin = TestClient(app, headers=ADMIN_HEADERS)


@pytest.fixture
def live(rig, monkeypatch):
    controller = rig[0]
    monkeypatch.setattr(main, "desktop_controller", controller)
    hook = lambda: controller.revoke_all("emergency-stop")  # noqa: E731
    main.tool_registry.add_emergency_stop_hook(hook)
    yield controller
    main.tool_registry._emergency_hooks.remove(hook)


def test_status_reports_disabled_by_default():
    assert api.get("/v1/desktop/status").json() == {"enabled": False, "indicator": False,
                                                    "grants": []}


def test_grant_endpoints_need_admin_and_drive_the_indicator(live):
    body = {"scopes": ["screen", "input"], "minutes": 5, "reason": "demo"}
    assert api.post("/v1/desktop/grants", json=body).status_code == 403
    created = admin.post("/v1/desktop/grants", json=body)
    assert created.status_code == 201 and created.json()["granted_by"]
    status = api.get("/v1/desktop/status").json()
    assert status["indicator"] is True and status["grants"][0]["scopes"] == ["input", "screen"]
    assert api.delete(f"/v1/desktop/grants/{created.json()['id']}").status_code == 403
    assert admin.delete(f"/v1/desktop/grants/{created.json()['id']}").status_code == 200
    assert admin.delete("/v1/desktop/grants/nope").status_code == 404
    assert api.get("/v1/desktop/status").json()["indicator"] is False


def test_grant_rejects_bad_input_and_emergency_stop(live):
    for body in ({"scopes": [], "minutes": 1, "reason": "x"},
                 {"scopes": ["input"], "minutes": 0, "reason": "x"},
                 {"scopes": ["input"], "minutes": 61, "reason": "x"},
                 {"scopes": ["input"], "minutes": 20, "reason": "too long"}):
        assert admin.post("/v1/desktop/grants", json=body).status_code == 422
    admin.post("/v1/desktop/grants", json={"scopes": ["input"], "minutes": 1, "reason": "x"})
    try:
        admin.post("/v1/emergency-stop", json={})
        assert api.get("/v1/desktop/status").json()["grants"] == []
        blocked = admin.post("/v1/desktop/grants",
                             json={"scopes": ["input"], "minutes": 1, "reason": "x"})
        assert blocked.status_code == 409
    finally:
        admin.delete("/v1/emergency-stop")


def test_disabled_controller_rejects_grants():
    assert admin.post("/v1/desktop/grants",
                      json={"scopes": ["input"], "minutes": 1, "reason": "x"}).status_code == 403


def test_status_needs_authentication():
    assert TestClient(app).get("/v1/desktop/status").status_code == 401


# ------------------------------------------------------------------ real backend (when present)
@pytest.mark.skipif(
    not ((os.environ.get("WAYLAND_DISPLAY") and shutil.which("grim"))
         or (os.environ.get("DISPLAY") and shutil.which("import"))),
    reason="no screenshot tool or display")
def test_linux_backend_takes_a_real_screenshot():
    try:
        width, height = png_size(LinuxBackend().screenshot())
    except Exception as exc:  # compositor may refuse headless capture
        pytest.skip(f"capture not permitted here: {exc}")
    assert width > 0 and height > 0


def test_linux_backend_without_tools_fails_closed(monkeypatch):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    backend = LinuxBackend()
    assert backend.status()["screenshot"] is None and backend.status()["input"] is None
    with pytest.raises(Exception, match="No screenshot tool"):
        backend.screenshot()
    with pytest.raises(Exception, match="xdotool"):
        backend.click(1, 1, "left")
    assert PermissionTier.CRITICAL > PermissionTier.PRIVILEGED
