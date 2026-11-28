"""Permission-gated screen and input control.

Seeing or driving the user's desktop needs two independent things: an exact one-time approval
for the action (the registry's normal gate) and an active, time-boxed, scoped *grant* that an
admin created and can revoke. Grants live in memory only, so a restart revokes everything, the
emergency stop revokes them immediately, and while any grant is active the dashboard and the
desktop shell show an indicator. Actions are rate limited and fully audited. Screenshots go into
sealed evidence, never into tool results or logs.
"""
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import ToolRegistry, ToolSpec
from jarvis_core.evidence import EvidenceStore
from jarvis_core.security import PermissionTier

SCOPES = frozenset({"screen", "input"})
MAX_GRANTS = 3
MAX_TYPED_CHARS = 500
KEY_PATTERN = re.compile(
    r"^(?:(?:ctrl|alt|shift|super)\+){0,3}(?:[a-z0-9]|F(?:[1-9]|1[0-2]))$"
    r"|^(?:Return|Escape|Tab|BackSpace|Up|Down|Left|Right|Home|End|Page_Up|Page_Down)$"
)
BUTTONS = {"left": "1", "middle": "2", "right": "3"}


class DesktopDenied(PermissionError):
    pass


class DesktopUnavailable(RuntimeError):
    pass


class DesktopBackend(Protocol):
    def status(self) -> dict[str, Any]: ...
    def screenshot(self) -> bytes: ...
    def screen_size(self) -> tuple[int, int]: ...
    def click(self, x: int, y: int, button: str) -> None: ...
    def type_text(self, text: str) -> None: ...
    def key(self, combo: str) -> None: ...


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        raise DesktopUnavailable("Screenshot is not a PNG image")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


class LinuxBackend:
    """grim (Wayland) or ImageMagick `import` (X11) for capture; xdotool for input.

    xdotool drives X11 and XWayland windows only; native Wayland windows cannot be driven
    without a compositor-specific portal, and `status()` says so.
    """

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout

    def _run(self, *args: str, binary: bool = False) -> bytes:
        try:
            done = subprocess.run(  # noqa: S603 - fixed tools, no shell, validated args
                list(args), capture_output=True, timeout=self.timeout, check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise DesktopUnavailable(f"{args[0]} failed: {type(exc).__name__}") from exc
        if done.returncode != 0:
            raise DesktopUnavailable(f"{args[0]} exited with {done.returncode}")
        return done.stdout

    def _capture_tool(self) -> str | None:
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("grim"):
            return "grim"
        if os.environ.get("DISPLAY") and shutil.which("import"):
            return "import"
        return None

    def status(self) -> dict[str, Any]:
        capture = self._capture_tool()
        return {
            "backend": "linux",
            "session": os.environ.get("XDG_SESSION_TYPE", "unknown"),
            "screenshot": capture,
            "input": "xdotool" if shutil.which("xdotool") and os.environ.get("DISPLAY") else None,
            "input_note": "xdotool controls X11/XWayland windows only",
        }

    def screenshot(self) -> bytes:
        tool = self._capture_tool()
        if tool == "grim":
            data = self._run("grim", "-")
        elif tool == "import":
            data = self._run("import", "-window", "root", "png:-")
        else:
            raise DesktopUnavailable("No screenshot tool (grim or ImageMagick import) is available")
        png_size(data)
        return data

    def screen_size(self) -> tuple[int, int]:
        return png_size(self.screenshot())

    def _xdotool(self, *args: str) -> None:
        if not (shutil.which("xdotool") and os.environ.get("DISPLAY")):
            raise DesktopUnavailable("xdotool and an X11/XWayland display are required")
        self._run("xdotool", *args)

    def click(self, x: int, y: int, button: str) -> None:
        self._xdotool("mousemove", str(x), str(y), "click", BUTTONS[button])

    def type_text(self, text: str) -> None:
        self._xdotool("type", "--delay", "20", "--", text)

    def key(self, combo: str) -> None:
        self._xdotool("key", "--", combo)


@dataclass
class Grant:
    id: str
    scopes: frozenset[str]
    granted_by: str
    reason: str
    expires_at: float
    actions: list[float] = field(default_factory=list)

    def public(self, now: float) -> dict[str, Any]:
        return {
            "id": self.id, "scopes": sorted(self.scopes), "granted_by": self.granted_by,
            "reason": self.reason, "expires_at": int(self.expires_at),
            "seconds_remaining": max(0, int(self.expires_at - now)),
        }


class DesktopController:
    def __init__(
        self,
        backend: DesktopBackend,
        audit: AuditLog | None = None,
        evidence: EvidenceStore | None = None,
        max_grant_seconds: int = 900,
        max_actions_per_minute: int = 30,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.backend = backend
        self._audit = audit
        self.evidence = evidence
        self.max_grant_seconds = max_grant_seconds
        self.max_actions_per_minute = max_actions_per_minute
        self._clock = clock
        self._lock = threading.Lock()
        self._grants: dict[str, Grant] = {}

    def _log(
        self, event: str, actor: str, subject: str, details: dict[str, Any] | None = None
    ) -> None:
        if self._audit is not None:
            self._audit.append(event, actor, subject, details)

    # ------------------------------------------------------------------ grants
    def _purge(self) -> None:
        now = self._clock()
        for grant_id in [g.id for g in self._grants.values() if g.expires_at <= now]:
            del self._grants[grant_id]
            self._log("desktop.grant_expired", "jarvis-core", grant_id)

    def grant(self, principal: str, scopes: list[str], seconds: int, reason: str) -> dict[str, Any]:
        chosen = frozenset(scopes)
        if not chosen or not chosen <= SCOPES:
            raise ValueError(f"scopes must be a non-empty subset of {sorted(SCOPES)}")
        if not 1 <= seconds <= self.max_grant_seconds:
            raise ValueError(f"duration must be 1-{self.max_grant_seconds} seconds")
        if not reason.strip() or len(reason) > 300:
            raise ValueError("a reason of at most 300 characters is required")
        with self._lock:
            self._purge()
            if len(self._grants) >= MAX_GRANTS:
                raise ValueError("too many active grants; revoke one first")
            grant = Grant(uuid.uuid4().hex, chosen, principal, reason.strip(),
                          self._clock() + seconds)
            self._grants[grant.id] = grant
        self._log("desktop.grant_created", principal, grant.id,
                  {"scopes": sorted(chosen), "seconds": seconds, "reason": grant.reason})
        return grant.public(self._clock())

    def revoke(self, grant_id: str, principal: str) -> bool:
        with self._lock:
            removed = self._grants.pop(grant_id, None) is not None
        if removed:
            self._log("desktop.grant_revoked", principal, grant_id)
        return removed

    def revoke_all(self, actor: str, reason: str = "revoked") -> int:
        with self._lock:
            ids = list(self._grants)
            self._grants.clear()
        for grant_id in ids:
            self._log("desktop.grant_revoked", actor, grant_id, {"reason": reason})
        return len(ids)

    def active(self) -> list[dict[str, Any]]:
        with self._lock:
            self._purge()
            now = self._clock()
            return [grant.public(now) for grant in self._grants.values()]

    def status(self) -> dict[str, Any]:
        grants = self.active()
        return {
            "enabled": True,
            "indicator": bool(grants),
            "grants": grants,
            "backend": self.backend.status(),
        }

    def _require(self, scope: str, actor: str, action: str) -> None:
        now = self._clock()
        with self._lock:
            self._purge()
            matching = [g for g in self._grants.values() if scope in g.scopes]
            if not matching:
                self._log("desktop.denied", actor, action, {"scope": scope})
                raise DesktopDenied(
                    f"No active desktop grant for scope {scope!r}; an admin must grant it first")
            grant = matching[0]
            grant.actions = [t for t in grant.actions if now - t < 60]
            if len(grant.actions) >= self.max_actions_per_minute:
                self._log("desktop.rate_limited", actor, action, {"grant": grant.id})
                raise DesktopDenied("Desktop action rate limit reached; wait a minute")
            grant.actions.append(now)

    # ------------------------------------------------------------------ actions
    def screenshot(self, actor: str = "jarvis-core") -> dict[str, Any]:
        self._require("screen", actor, "screenshot")
        if self.evidence is None:
            raise DesktopUnavailable("Evidence storage is not configured")
        data = self.backend.screenshot()
        width, height = png_size(data)
        evidence_id, directory = self.evidence.create()
        try:
            (directory / "screenshot.png").write_bytes(data)
            manifest = self.evidence.seal(evidence_id, {
                "kind": "desktop.screenshot", "summary": f"desktop screenshot {width}x{height}",
                "width": width, "height": height,
            })
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)  # no half-written, unsealed evidence
            raise
        self._log("desktop.action", actor, "screenshot", {"evidence_id": evidence_id})
        return {"evidence_id": evidence_id, "manifest_sha256": manifest["manifest_sha256"],
                "width": width, "height": height, "bytes": len(data)}

    def click(
        self, x: int, y: int, button: str = "left", actor: str = "jarvis-core"
    ) -> dict[str, Any]:
        if button not in BUTTONS:
            raise ValueError(f"button must be one of {sorted(BUTTONS)}")
        for value in (x, y):
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError("x and y must be non-negative integers")
        self._require("input", actor, "click")
        width, height = self.backend.screen_size()
        if x >= width or y >= height:
            raise ValueError(f"coordinates must be inside the {width}x{height} screen")
        self.backend.click(x, y, button)
        self._log("desktop.action", actor, "click", {"x": x, "y": y, "button": button})
        return {"clicked": {"x": x, "y": y, "button": button}}

    def type_text(self, text: str, actor: str = "jarvis-core") -> dict[str, Any]:
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_TYPED_CHARS:
            raise ValueError(f"text must be 1-{MAX_TYPED_CHARS} characters")
        if any(ord(c) < 32 and c not in "\n\t" for c in text) or "\x7f" in text:
            raise ValueError("text must not contain control characters")
        self._require("input", actor, "type")
        self.backend.type_text(text)
        # The text itself is not logged: it may be a password or private message.
        self._log("desktop.action", actor, "type", {"characters": len(text)})
        return {"typed_characters": len(text)}

    def key(self, combo: str, actor: str = "jarvis-core") -> dict[str, Any]:
        if not isinstance(combo, str) or not KEY_PATTERN.fullmatch(combo):
            raise ValueError("combo must be like ctrl+s, alt+F4 or Return")
        self._require("input", actor, "key")
        self.backend.key(combo)
        self._log("desktop.action", actor, "key", {"combo": combo})
        return {"pressed": combo}


def default_backend() -> DesktopBackend:
    return LinuxBackend()


def install_desktop_tools(registry: ToolRegistry, controller: DesktopController) -> None:
    def only(arguments: dict[str, Any], allowed: set[str], required: set[str], tool: str) -> None:
        if set(arguments) - allowed or not required <= set(arguments):
            raise ValueError(f"{tool} requires {sorted(required)} and nothing else")

    def screenshot(arguments: dict[str, Any]) -> dict[str, Any]:
        only(arguments, set(), set(), "desktop.screenshot")
        return controller.screenshot()

    def click(arguments: dict[str, Any]) -> dict[str, Any]:
        only(arguments, {"x", "y", "button"}, {"x", "y"}, "desktop.click")
        return controller.click(arguments["x"], arguments["y"], arguments.get("button", "left"))

    def type_text(arguments: dict[str, Any]) -> dict[str, Any]:
        only(arguments, {"text"}, {"text"}, "desktop.type")
        return controller.type_text(arguments["text"])

    def key(arguments: dict[str, Any]) -> dict[str, Any]:
        only(arguments, {"combo"}, {"combo"}, "desktop.key")
        return controller.key(arguments["combo"])

    def add(name: str, description: str, tier: PermissionTier, handler: Any,
            properties: dict[str, Any], required: list[str]) -> None:
        registry.register(ToolSpec(
            name=name, description=description, tier=tier, read_only=False, handler=handler,
            input_schema={"type": "object", "properties": properties, "required": required,
                          "additionalProperties": False}))

    registry.add_emergency_stop_hook(lambda: controller.revoke_all("emergency-stop",
                                                                   "emergency stop"))
    add("desktop.screenshot",
        "Capture the screen into sealed evidence. Needs an approval and an active 'screen' grant.",
        PermissionTier.PRIVILEGED, screenshot, {}, [])
    add("desktop.click",
        "Move the pointer and click. Needs an approval and an active 'input' grant.",
        PermissionTier.PRIVILEGED, click,
        {"x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0},
         "button": {"enum": sorted(BUTTONS)}}, ["x", "y"])
    add("desktop.type",
        "Type text at the focused window. Needs an approval and an active 'input' grant.",
        PermissionTier.CRITICAL, type_text,
        {"text": {"type": "string", "minLength": 1, "maxLength": MAX_TYPED_CHARS}}, ["text"])
    add("desktop.key",
        "Press a key or shortcut. Needs an approval and an active 'input' grant.",
        PermissionTier.CRITICAL, key, {"combo": {"type": "string", "maxLength": 40}}, ["combo"])

