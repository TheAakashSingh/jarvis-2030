from typing import TypedDict


class JarvisGraphState(TypedDict, total=False):
    goal: str
    plan: list[str]
    status: str
    note: str


def build_planning_graph():
    """Build an optional LangGraph planning-only graph. It never invokes tools."""
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise RuntimeError(
            'Install the optional dependency with: pip install -e ".[orchestration]"'
        ) from exc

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
