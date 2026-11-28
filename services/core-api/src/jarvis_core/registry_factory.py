"""One place that assembles the tool registry from settings for the API, worker and MCP server."""
import os
from pathlib import Path
from typing import Any

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import ToolRegistry, build_core_registry
from jarvis_core.chrome_tabs import install_chrome_tabs
from jarvis_core.config import Settings
from jarvis_core.desktop import DesktopController, install_desktop_tools
from jarvis_core.worker_tools import install_worker_tools
from jarvis_core.workspace import Workspace


def build_workspace(settings: Settings) -> Workspace:
    # JARVIS's own databases and stop marker must never be readable through the workspace.
    root = Path(os.path.realpath(settings.workspace))
    private: set[Path] = set()
    for configured in (
        settings.memory_db_path, settings.task_db_path, settings.approval_db_path,
        settings.audit_db_path, settings.conversation_db_path, settings.emergency_stop_path,
    ):
        path = Path(os.path.realpath(configured))
        private.update(
            path.with_name(path.name + suffix) for suffix in ("", "-wal", "-shm", "-journal")
        )
        if root in path.parent.parents:  # a data directory nested inside the workspace
            private.add(path.parent)
    return Workspace(settings.workspace, denied_paths=sorted(private))


def build_registry(
    settings: Settings,
    memory_store: Any,
    audit_log: AuditLog | None,
    approval_store: ApprovalStore | None,
    desktop: DesktopController | None = None,
) -> ToolRegistry:
    workspace = build_workspace(settings)
    return build_core_registry(
        memory_store,
        audit_log,
        approval_store,
        emergency_stop_path=settings.emergency_stop_path,
        workspace=workspace,
        extensions=[
            lambda registry: install_worker_tools(registry, settings, workspace),
            lambda registry: install_desktop_tools(registry, desktop) if desktop else None,
            lambda registry: install_chrome_tabs(registry, settings.chrome_devtools_url)
            if settings.chrome_devtools_url else None,
        ],
    )
