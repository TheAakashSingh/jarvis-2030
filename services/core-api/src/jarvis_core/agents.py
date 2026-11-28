from typing import Any


def agent_catalog() -> list[dict[str, Any]]:
    """Report truthful adapter readiness; source availability is not runtime readiness."""
    return [
        {
            "id": "jarvis-supervisor",
            "name": "JARVIS Supervisor",
            "status": "active",
            "capabilities": ["policy", "tool-routing", "verification-boundary"],
            "authority": "control-plane",
        },
        {
            "id": "langgraph",
            "name": "LangGraph",
            "status": "integrated",
            "capabilities": ["stateful-workflow", "supervisor-execution-graph"],
            "authority": "workflow-engine-only",
        },
        {
            "id": "mcp",
            "name": "MCP Python SDK",
            "status": "integrated",
            "capabilities": ["standard-tool-server"],
            "authority": "protocol-adapter-only",
        },
        {
            "id": "openhands",
            "name": "OpenHands SDK",
            "status": "source-vendored-worker-disabled",
            "capabilities": ["coding-agent"],
            "reason": (
                "Isolated workspace, Agent Server authentication and approval "
                "adapter pending."
            ),
        },
        {
            "id": "browser-use",
            "name": "Browser Use",
            "status": "source-vendored-worker-disabled",
            "capabilities": ["browser-automation"],
            "reason": "Dedicated browser profile, domain policy and approval adapter pending.",
        },
        {
            "id": "voice",
            "name": "openWakeWord + faster-whisper",
            "status": "source-vendored-runtime-disabled",
            "capabilities": ["wake-word", "speech-to-text"],
            "reason": (
                "Audio device lifecycle, model download, push-to-talk and "
                "privacy controls pending."
            ),
        },
        {
            "id": "erictechpro-jarvis",
            "name": "EricTechPro Jarvis",
            "status": "isolated-reference-only",
            "capabilities": ["desktop-ux-reference"],
            "reason": (
                "AGPL-3.0 component remains isolated pending licence and "
                "product-boundary review."
            ),
        },
    ]
