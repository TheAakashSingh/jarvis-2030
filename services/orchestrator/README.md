# Orchestrator

The initial `TaskOrchestrator` only transitions an accepted task into planning. It does not yet persist tasks, call LangGraph, dispatch agents or run tools.

Next implementation requirements: durable state, idempotency, cancellation, deadlines, task dependency graph, human approval binding, evidence capture and verifier stage. LangGraph may implement graph execution behind JARVIS-owned contracts.
