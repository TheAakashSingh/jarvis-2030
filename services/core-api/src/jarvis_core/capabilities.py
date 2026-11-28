import hashlib
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import SYSTEM_ACTOR, AuditLog
from jarvis_core.memory import MemoryCreate, SQLiteMemoryStore
from jarvis_core.security import OBSERVE_ALLOWLIST, ActionProposal, PermissionTier, evaluate_action
from jarvis_core.system_tools import system_health
from jarvis_core.workspace import Workspace

ToolHandler = Callable[[dict[str, Any]], Any]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    tier: PermissionTier
    read_only: bool
    handler: ToolHandler
    input_schema: dict[str, Any]


class ToolRegistry:
    """JARVIS-owned capability registry. Every invocation passes through policy."""

    def __init__(
        self,
        audit_log: AuditLog | None = None,
        approval_store: ApprovalStore | None = None,
        emergency_stop_path: str = "./data/EMERGENCY_STOP",
    ) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._audit_log = audit_log
        self._approval_store = approval_store
        self._emergency_stop_path = Path(emergency_stop_path)
        self._emergency_hooks: list[Callable[[], object]] = []

    @property
    def emergency_stopped(self) -> bool:
        env_value = os.getenv("JARVIS_EMERGENCY_STOP", "").lower()
        return self._emergency_stop_path.exists() or env_value in {
            "1", "true", "yes", "on"
        }

    def add_emergency_stop_hook(self, hook: Callable[[], object]) -> None:
        """Run `hook` whenever the stop is activated (for example to kill sandbox containers)."""
        self._emergency_hooks.append(hook)

    def set_emergency_stop(
        self, enabled: bool, actor: str, reason: str | None = None
    ) -> None:
        if enabled:
            self._emergency_stop_path.parent.mkdir(parents=True, exist_ok=True)
            self._emergency_stop_path.write_text("Emergency stop activated", encoding="utf-8")
        else:
            self._emergency_stop_path.unlink(missing_ok=True)
        if enabled:
            for hook in self._emergency_hooks:
                try:
                    hook()
                except Exception:  # noqa: BLE001 - the stop itself must always succeed
                    self._audit("emergency_stop.hook_failed", "emergency-stop", actor=actor)
        event = "emergency_stop.activated" if enabled else "emergency_stop.released"
        self._audit(
            event, "emergency-stop", {"enabled": enabled, "reason": reason}, actor=actor
        )

    def _audit(
        self,
        event_type: str,
        name: str,
        details: dict[str, Any] | None = None,
        *,
        actor: str = SYSTEM_ACTOR,
    ) -> None:
        if self._audit_log is not None:
            self._audit_log.append(event_type, actor=actor, subject=name, details=details)

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Tool already registered: {spec.name}")
        if spec.tier == PermissionTier.OBSERVE:
            if not spec.read_only or spec.name not in OBSERVE_ALLOWLIST:
                raise ValueError("Observe-tier tools must be read-only and explicitly allowlisted")
        elif spec.read_only:
            raise ValueError("Non-observe tools cannot be registered as read-only")
        self._tools[spec.name] = spec

    def spec(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "permission_tier": f"T{int(spec.tier)}",
                "read_only": spec.read_only,
                "input_schema": spec.input_schema,
            }
            for spec in sorted(self._tools.values(), key=lambda item: item.name)
        ]

    def invoke(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        approval_id: UUID | None = None,
        target: str = "jarvis-local-runtime",
        rationale: str = "Invocation requested through the JARVIS capability registry",
        *,
        actor: str = SYSTEM_ACTOR,
    ) -> dict[str, Any]:
        """Run a tool through policy. `actor` is the authenticated principal."""
        spec = self._tools.get(name)
        if spec is None:
            self._audit("tool.unknown", name, actor=actor)
            raise KeyError(f"Unknown tool: {name}")
        if self.emergency_stopped and spec.tier != PermissionTier.OBSERVE:
            self._audit("tool.emergency_stop_denied", name, actor=actor)
            raise PermissionError("JARVIS emergency stop is active")
        payload = arguments or {}
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), default=str
        ).encode("utf-8")
        arguments_digest = hashlib.sha256(encoded).hexdigest()
        action = ActionProposal(
            tool_name=spec.name,
            tier=spec.tier,
            target=target,
            rationale=rationale,
            arguments=payload,
        )
        decision = evaluate_action(action)
        if not decision.allowed:
            approved = False
            if approval_id is not None and self._approval_store is not None:
                try:
                    approved = self._approval_store.consume(approval_id, action)
                except Exception as exc:
                    # Fail closed: an unreadable approval store never permits execution.
                    self._audit(
                        "tool.approval_error", spec.name,
                        {"arguments_sha256": arguments_digest,
                         "error_type": type(exc).__name__},
                        actor=actor,
                    )
                    raise PermissionError("Approval store unavailable; action denied") from exc
            if not approved:
                self._audit(
                    "tool.denied", spec.name,
                    {"arguments_sha256": arguments_digest, "reason": decision.reason},
                    actor=actor,
                )
                raise PermissionError(decision.reason)
            decision.allowed = True
            decision.reason = "Exact one-time approval consumed"
            self._audit(
                "tool.approval_consumed", spec.name,
                {"approval_id": str(approval_id), "arguments_sha256": arguments_digest},
                actor=actor,
            )
        try:
            result = spec.handler(payload)
        except Exception as exc:
            self._audit(
                "tool.failed", spec.name,
                {"arguments_sha256": arguments_digest, "error_type": type(exc).__name__},
                actor=actor,
            )
            raise
        self._audit(
            "tool.completed", spec.name,
            {"arguments_sha256": arguments_digest},
            actor=actor,
        )
        return {
            "tool": spec.name,
            "result": result,
            "policy": decision.model_dump(),
        }


def build_core_registry(
    memory_store: SQLiteMemoryStore,
    audit_log: AuditLog | None = None,
    approval_store: ApprovalStore | None = None,
    emergency_stop_path: str = "./data/EMERGENCY_STOP",
    *,
    workspace: Workspace | None = None,
    extensions: Sequence[Callable[[ToolRegistry], None]] = (),
) -> ToolRegistry:
    """Register the core tools; `extensions` add optional ones (for example sandboxed workers)."""
    registry = ToolRegistry(audit_log, approval_store, emergency_stop_path)

    def health_handler(arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments:
            raise ValueError("system.health accepts no arguments")
        return system_health()

    def memory_search_handler(arguments: dict[str, Any]) -> list[dict[str, Any]]:
        unknown = set(arguments) - {"query", "limit"}
        if unknown:
            raise ValueError(f"Unsupported memory.search arguments: {sorted(unknown)}")
        query = arguments.get("query", "")
        limit = arguments.get("limit", 20)
        if not isinstance(query, str) or len(query) > 200:
            raise ValueError("query must be a string of at most 200 characters")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        return memory_store.search(query, limit)

    def memory_write_handler(arguments: dict[str, Any]) -> dict[str, Any]:
        unknown = set(arguments) - {"content", "kind", "source", "confidence", "retention"}
        if unknown:
            raise ValueError(f"Unsupported memory.write arguments: {sorted(unknown)}")
        record = MemoryCreate(**arguments, provenance={"origin": "tool:memory.write"})
        return memory_store.add(record)

    registry.register(
        ToolSpec(
            name="system.health",
            description="Read CPU, memory, root disk and platform health; no writes.",
            tier=PermissionTier.OBSERVE,
            read_only=True,
            handler=health_handler,
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        )
    )
    registry.register(
        ToolSpec(
            name="memory.search",
            description="Search JARVIS local memory using a bounded text query.",
            tier=PermissionTier.OBSERVE,
            read_only=True,
            handler=memory_search_handler,
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 200},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "additionalProperties": False,
            },
        )
    )
    registry.register(
        ToolSpec(
            name="memory.write",
            description="Save a note to JARVIS local memory. Requires exact one-time approval.",
            tier=PermissionTier.OPERATE,
            read_only=False,
            handler=memory_write_handler,
            input_schema={
                "type": "object",
                "properties": {
                    "content": {"type": "string", "minLength": 1, "maxLength": 10000},
                    "kind": {"type": "string"},
                    "source": {"type": "string", "maxLength": 200},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "retention": {"type": "string"},
                },
                "required": ["content"],
                "additionalProperties": False,
            },
        )
    )
    if workspace is not None:
        _register_workspace_tools(registry, workspace)
    for extension in extensions:
        extension(registry)
    return registry


def _register_workspace_tools(registry: ToolRegistry, workspace: Workspace) -> None:
    def list_handler(arguments: dict[str, Any]) -> dict[str, Any]:
        unknown = set(arguments) - {"path", "recursive", "limit"}
        if unknown:
            raise ValueError(f"Unsupported filesystem.list arguments: {sorted(unknown)}")
        recursive = arguments.get("recursive", False)
        limit = arguments.get("limit")
        if not isinstance(recursive, bool):
            raise ValueError("recursive must be a boolean")
        if limit is not None and (
            not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000
        ):
            raise ValueError("limit must be an integer between 1 and 1000")
        return workspace.list(arguments.get("path", "."), recursive, limit)

    def read_handler(arguments: dict[str, Any]) -> dict[str, Any]:
        unknown = set(arguments) - {"path", "offset", "max_bytes"}
        if unknown:
            raise ValueError(f"Unsupported filesystem.read arguments: {sorted(unknown)}")
        if "path" not in arguments:
            raise ValueError("path is required")
        return workspace.read(
            arguments["path"], arguments.get("offset", 0), arguments.get("max_bytes")
        )

    registry.register(
        ToolSpec(
            name="filesystem.list",
            description=(
                "List files in the workspace. Paths are confined to the workspace; secrets and "
                "JARVIS data are hidden. Read-only."
            ),
            tier=PermissionTier.OBSERVE,
            read_only=True,
            handler=list_handler,
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 1000},
                    "recursive": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
                },
                "additionalProperties": False,
            },
        )
    )
    registry.register(
        ToolSpec(
            name="filesystem.read",
            description=(
                "Read a text file from the workspace (bounded, confined, secrets denied). "
                "Read-only."
            ),
            tier=PermissionTier.OBSERVE,
            read_only=True,
            handler=read_handler,
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 1000},
                    "offset": {"type": "integer", "minimum": 0},
                    "max_bytes": {"type": "integer", "minimum": 1},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        )
    )
