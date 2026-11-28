from typing import Any, TypedDict

from jarvis_core.audit import SYSTEM_ACTOR
from jarvis_core.capabilities import ToolRegistry


class JarvisGraphState(TypedDict, total=False):
    goal: str
    plan: list[str]
    status: str
    note: str
    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any]
    error: str
    actor: str


def _langgraph_imports():
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise RuntimeError(
            'Install the optional dependency with: pip install -e ".[orchestration]"'
        ) from exc
    return END, START, StateGraph


def build_planning_graph():
    """Build a planning-only graph; it deliberately has no tool executor."""

    END, START, StateGraph = _langgraph_imports()

    def understand(state: JarvisGraphState) -> JarvisGraphState:
        goal = state.get("goal", "").strip()
        if not goal:
            return {"status": "rejected", "note": "A non-empty goal is required."}
        return {"status": "planning", "note": "Goal received; no tools will be executed."}

    def plan(state: JarvisGraphState) -> JarvisGraphState:
        goal = state.get("goal", "").strip()
        if not goal:
            return {"plan": [], "status": "rejected"}
        return {
            "plan": [
                "Clarify success criteria and constraints",
                f"Identify capabilities needed for: {goal}",
                "Check permissions and data sensitivity",
                "Request approval before write-capable or privileged actions",
                "Execute only after an approved tool plan exists",
                "Verify results using independent evidence",
            ],
            "status": "awaiting_approval",
            "note": "Planning complete. No tools were called.",
        }

    graph = StateGraph(JarvisGraphState)
    graph.add_node("understand", understand)
    graph.add_node("plan", plan)
    graph.add_edge(START, "understand")
    graph.add_edge("understand", "plan")
    graph.add_edge("plan", END)
    return graph.compile()


def build_supervisor_graph(registry: ToolRegistry):
    """Execute one explicitly selected tool through the JARVIS policy registry."""

    END, START, StateGraph = _langgraph_imports()

    def execute(state: JarvisGraphState) -> JarvisGraphState:
        tool_name = state.get("tool_name", "")
        try:
            result = registry.invoke(
                tool_name,
                state.get("arguments", {}),
                actor=state.get("actor", SYSTEM_ACTOR),
            )
        except (KeyError, PermissionError, ValueError) as exc:
            return {"status": "blocked" if isinstance(exc, PermissionError) else "failed",
                    "error": str(exc)}
        return {"status": "completed", "result": result}

    graph = StateGraph(JarvisGraphState)
    graph.add_node("policy_gated_tool", execute)
    graph.add_edge(START, "policy_gated_tool")
    graph.add_edge("policy_gated_tool", END)
    return graph.compile()
