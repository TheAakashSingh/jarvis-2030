"""Standalone task worker: `jarvis-worker` (or `python -m jarvis_core.worker`).

Runs against the same databases, approval store and emergency-stop marker as the API,
so the stop and every approval apply to it exactly as they do to API-triggered calls.
"""
import logging
import signal
import threading

from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import build_core_registry
from jarvis_core.config import settings
from jarvis_core.memory import build_memory_store
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.runtime import build_worker


def main() -> None:
    logging.basicConfig(level=settings.log_level)
    audit_log = AuditLog(settings.audit_db_path)
    registry = build_core_registry(
        build_memory_store(settings.memory_db_path, settings.database_url),
        audit_log,
        ApprovalStore(settings.approval_db_path),
        emergency_stop_path=settings.emergency_stop_path,
    )
    worker = build_worker(settings, TaskOrchestrator(settings.task_db_path, audit_log), registry)
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    worker.start()
    logging.getLogger("jarvis.worker").info("worker %s started", settings.worker_id)
    stop.wait()
    worker.stop()


if __name__ == "__main__":
    main()
