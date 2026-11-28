from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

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

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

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
            raise KeyError(f"Unknown tool: {name}")
        payload = arguments or {}
        decision = evaluate_action(
            ActionProposal(
                tool_name=spec.name,
                tier=spec.tier,
                target="jarvis-local-runtime",
                rationale="Invocation requested through the JARVIS capability registry",
            )
        )
        if not decision.allowed:
            raise PermissionError(decision.reason)
        result = spec.handler(payload)
        return {
            "tool": spec.name,
            "result": result,
            "policy": decision.model_dump(),
        }


def build_core_registry(memory_store: SQLiteMemoryStore) -> ToolRegistry:
    registry = ToolRegistry()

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
