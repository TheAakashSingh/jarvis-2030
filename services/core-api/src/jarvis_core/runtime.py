"""Shared construction of the planner and task runner for the API and standalone worker."""
from jarvis_core.capabilities import ToolRegistry
from jarvis_core.config import Settings
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.planning import GeminiPlanner, OllamaPlanner, Planner, RuleBasedPlanner
from jarvis_core.runner import LocalWorker, RunnerSettings, TaskRunner


def build_planner(settings: Settings, registry: ToolRegistry) -> Planner:
    rule_based = RuleBasedPlanner(registry)
    if settings.planner == "gemini":
        return GeminiPlanner(
            registry,
            api_key=settings.gemini_api_key or "",
            model=settings.gemini_model,
            fallback=rule_based,
        )
    if settings.planner == "ollama":
        return OllamaPlanner(
            registry,
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            fallback=rule_based,
        )
    return rule_based


def build_worker(
    settings: Settings, orchestrator: TaskOrchestrator, registry: ToolRegistry
) -> LocalWorker:
    runner = TaskRunner(
        orchestrator,
        registry,
        build_planner(settings, registry),
        worker_id=settings.worker_id,
        settings=RunnerSettings(
            lease_seconds=settings.worker_lease_seconds,
            retry_base_seconds=settings.worker_retry_base_seconds,
        ),
    )
    return LocalWorker(runner, settings.worker_poll_seconds)
