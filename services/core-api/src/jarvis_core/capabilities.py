from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
from typing import Any

from jarvis_core.audit import AuditLog
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.security import ActionProposal, PermissionTier, evaluate_action
from jarvis_core.system_tools import system_health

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

    def __init__(self, audit_log: AuditLog | None = None) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._audit_log = audit_log

    def _audit(
        self, event_type: str, name: str, details: dict[str, Any] | None = None
    ) -> None:
        if self._audit_log is not None:
            self._audit_log.append(
                event_type, actor="jarvis-core", subject=name, details=details
            )

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Tool already registered: {spec.name}")
        self._tools[spec.name] = spec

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

    def invoke(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = self._tools.get(name)
        if spec is None:
            self._audit("tool.unknown", name)
            raise KeyError(f"Unknown tool: {name}")
        payload = arguments or {}
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), default=str
        ).encode("utf-8")
        arguments_digest = hashlib.sha256(encoded).hexdigest()
        decision = evaluate_action(
            ActionProposal(
                tool_name=spec.name,
                tier=spec.tier,
                target="jarvis-local-runtime",
                rationale="Invocation requested through the JARVIS capability registry",
            )
        )
        if not decision.allowed:
            self._audit(
                "tool.denied", spec.name,
                {"arguments_sha256": arguments_digest, "reason": decision.reason},
            )
            raise PermissionError(decision.reason)
        try:
            result = spec.handler(payload)
        except Exception as exc:
            self._audit(
                "tool.failed", spec.name,
                {"arguments_sha256": arguments_digest, "error_type": type(exc).__name__},
            )
            raise
        self._audit(
            "tool.completed", spec.name,
            {"arguments_sha256": arguments_digest},
        )
        return {
            "tool": spec.name,
            "result": result,
            "policy": decision.model_dump(),
        }


def build_core_registry(
    memory_store: SQLiteMemoryStore, audit_log: AuditLog | None = None
) -> ToolRegistry:
    registry = ToolRegistry(audit_log)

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
    return registry
