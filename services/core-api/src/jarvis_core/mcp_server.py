"""Optional MCP stdio server exposing only JARVIS-approved read-only tools."""

from mcp.server import MCPServer

from jarvis_core.capabilities import build_core_registry
from jarvis_core.config import settings
from jarvis_core.memory import SQLiteMemoryStore

mcp = MCPServer("JARVIS 2030")
_registry = build_core_registry(SQLiteMemoryStore(settings.memory_db_path))


@mcp.tool()
def system_health() -> dict[str, object]:
    """Read CPU, memory, root disk and platform health."""
    return _registry.invoke("system.health")["result"]


@mcp.tool()
def memory_search(query: str = "", limit: int = 20) -> list[dict[str, object]]:
    """Search JARVIS local memory with a bounded query."""
    return _registry.invoke("memory.search", {"query": query, "limit": limit})["result"]


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
