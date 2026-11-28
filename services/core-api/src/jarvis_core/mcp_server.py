"""Optional MCP stdio server exposing only JARVIS-approved read-only tools.

Every call goes through the same registry as the HTTP API, so it is policy-gated,
honours the persisted emergency stop and is written to the hash-chained audit log
under a distinct actor.
"""

from mcp.server import MCPServer

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import build_core_registry
from jarvis_core.config import settings
from jarvis_core.memory import build_memory_store

MCP_ACTOR = "mcp-stdio"

mcp = MCPServer("JARVIS 2030")
_registry = build_core_registry(
    build_memory_store(settings.memory_db_path, settings.database_url),
    AuditLog(settings.audit_db_path),
    ApprovalStore(settings.approval_db_path),
    emergency_stop_path=settings.emergency_stop_path,
)


@mcp.tool()
def system_health() -> dict[str, object]:
    """Read CPU, memory, root disk and platform health."""
    return _registry.invoke("system.health", actor=MCP_ACTOR)["result"]


@mcp.tool()
def memory_search(query: str = "", limit: int = 20) -> list[dict[str, object]]:
    """Search JARVIS local memory with a bounded query."""
    return _registry.invoke(
        "memory.search", {"query": query, "limit": limit}, actor=MCP_ACTOR
    )["result"]


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
