"""Local task runner: plans, executes and verifies claimed tasks.

Safety properties (each is covered by tests/test_task_runtime.py):

* Every step goes through `ToolRegistry.invoke`, so policy, approvals, the emergency
  stop and the audit log apply exactly as they do for direct API calls.
* A step that needs approval pauses the task (AWAITING_APPROVAL) and releases the lease;
  it runs only with an exact, one-time approval for that step's own action.
* Retries use bounded exponential backoff and apply only to read-only steps. A step that
  consumed an approval is never retried automatically (it would need a fresh approval).
* After a worker crash, a read-only step is re-run; a step that may have had side effects
  sends the task to REQUIRES_ATTENTION instead of repeating them.
* Cancellation is cooperative at step boundaries and during backoff waits.
* A task succeeds only after every step's acceptance checks passed and were re-verified.
"""
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from jarvis_core.capabilities import ToolRegistry, ToolSpec
from jarvis_core.orchestration import TaskOrchestrator
from jarvis_core.planning import Plan, Planner, PlanStep, digest, evaluate_acceptance, validate_plan
from jarvis_core.schemas import TaskRecord
from jarvis_core.security import ActionProposal, PermissionTier, evaluate_action

logger = logging.getLogger("jarvis.runner")

MAX_STORED_RESULT_CHARS = 20_000
LEASE_SLICE_SECONDS = 5.0


class _Stop(Exception):
    """Internal: the task is no longer ours (cancelled, paused, finished or lease lost)."""


@dataclass
class RunnerSettings:
    lease_seconds: int = 30
    retry_base_seconds: float = 1.0
    retry_cap_seconds: float = 30.0


def bounded_result(result: Any) -> Any:
    """Keep stored step output small; large output is replaced by a digest and preview."""
    encoded = json.dumps(result, default=str)
    if len(encoded) <= MAX_STORED_RESULT_CHARS:
        return result
    return {"truncated": True, "sha256": digest(result), "preview": encoded[:2000]}


class TaskRunner:
    def __init__(
        self,
        orchestrator: TaskOrchestrator,
        registry: ToolRegistry,
        planner: Planner,
        worker_id: str = "local-worker",
        settings: RunnerSettings | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.orchestrator = orchestrator
        self.registry = registry
        self.planner = planner
        self.worker_id = worker_id
        self.settings = settings or RunnerSettings()
        self.actor = f"worker:{worker_id}"
        self._sleep = sleep

    # ------------------------------------------------------------------ entry points

    def run_next(self) -> TaskRecord | None:
        """Claim and fully process at most one task; None when there is nothing to do."""
        if self.registry.emergency_stopped:
            return None
        task = self.orchestrator.claim_next(
            self.worker_id, self.settings.lease_seconds, actor=self.actor
        )
        if task is None:
            return None
        return self.process(task)

    def process(self, task: TaskRecord) -> TaskRecord:
        try:
            self._process(task)
        except (_Stop, PermissionError, TimeoutError):
            # Cancelled, paused, lease lost or a budget ended the task; the orchestrator
            # already recorded the resulting state.
            pass
        return self.orchestrator.get(task.id) or task

    # ----------------------------------------------------------------------- planning

    def _plan_for(self, task: TaskRecord) -> Plan:
        plan = self.orchestrator.get_plan(task.id)
        if plan is not None:
            return plan
        try:
            plan = self.planner.plan(task.goal, task.constraints)
        except Exception as exc:  # a planner bug must not crash the worker loop
            logger.exception("planner failed")
            plan = Plan(
                goal=task.goal,
                planner=getattr(self.planner, "name", "unknown"),
                unsupported_reason=f"Planner error: {type(exc).__name__}",
            )
        problems = validate_plan(plan, self.registry, task.max_steps)
        if problems:
            plan = Plan(
                goal=task.goal,
                planner=plan.planner,
                unsupported_reason="Invalid plan: " + "; ".join(problems)[:450],
            )
        self.orchestrator.set_plan(task.id, self.worker_id, plan, self.actor)
        return plan

    def _process(self, task: TaskRecord) -> None:
        plan = self._plan_for(task)
        if plan.unsupported_reason or not plan.steps:
            self.orchestrator.require_attention(
                task.id, self.worker_id,
                plan.unsupported_reason or "The plan has no executable steps.",
                self.actor,
            )
            return
        # A plan stored earlier (or supplied by the caller) is re-validated every run
        # because the registry can change between runs.
        problems = validate_plan(plan, self.registry, task.max_steps)
        if problems:
            self.orchestrator.fail_task(
                task.id, self.worker_id, "Stored plan is no longer valid: " + problems[0],
                "invalid_plan", self.actor,
            )
            return

        by_id = {step.id: step for step in plan.steps}
        for step_id in self.orchestrator.interrupted_steps(task.id):
            spec = self.registry.spec(by_id[step_id].tool_name)
            if spec is None or spec.tier != PermissionTier.OBSERVE:
                self.orchestrator.require_attention(
                    task.id, self.worker_id,
                    f"Step {step_id} was interrupted by a worker failure and may have had "
                    "side effects; an operator must decide whether to requeue it.",
                    self.actor, {"step_id": step_id},
                )
                return

        statuses = {row["step_id"]: row["status"] for row in self.orchestrator.steps(task.id)}
        for step in plan.steps:
            if statuses.get(step.id) == "succeeded":
                continue
            self._run_step(task, step)
        self._verify_and_finish(task, plan)

    # --------------------------------------------------------------------- one step

    def _ensure_owned(self, task: TaskRecord) -> None:
        if not self.orchestrator.is_owned(task.id, self.worker_id):
            raise _Stop

    def _needs_approval(self, spec: ToolSpec, step: PlanStep) -> bool:
        decision = evaluate_action(
            ActionProposal(
                tool_name=spec.name, tier=spec.tier, target=step.target,
                rationale=step.rationale, arguments=step.arguments,
            )
        )
        return not decision.allowed

    def _run_step(self, task: TaskRecord, step: PlanStep) -> None:
        tid = task.id
        spec = self.registry.spec(step.tool_name)
        if spec is None:
            self.orchestrator.fail_task(
                tid, self.worker_id, f"Unknown tool: {step.tool_name}", "unknown_tool", self.actor
            )
            raise _Stop
        needs_approval = self._needs_approval(spec, step)

        while True:
            self._ensure_owned(task)
            self.orchestrator.extend_lease(
                tid, self.worker_id, self.settings.lease_seconds, self.actor
            )
            if self.registry.emergency_stopped and spec.tier != PermissionTier.OBSERVE:
                self.orchestrator.release(
                    tid, self.worker_id,
                    "Emergency stop active; the task is paused until an admin releases it.",
                    "task.paused_emergency_stop", self.actor,
                )
                raise _Stop

            approval_id: UUID | None = None
            if needs_approval:
                approval_id = self.orchestrator.step_approval_id(tid, step.id)
                if approval_id is None:
                    self.orchestrator.pause_for_approval(
                        tid, self.worker_id, step.id, self.actor
                    )
                    raise _Stop

            attempt = self.orchestrator.begin_step(tid, self.worker_id, step.id, self.actor)
            try:
                outcome = self.registry.invoke(
                    step.tool_name, step.arguments, approval_id=approval_id,
                    target=step.target, rationale=step.rationale, actor=self.actor,
                )
            except PermissionError as exc:
                self._handle_denied(task, step, attempt, needs_approval, str(exc))
                raise _Stop from exc
            except (KeyError, ValueError) as exc:
                self.orchestrator.fail_step(
                    tid, self.worker_id, step.id, f"{type(exc).__name__}: {exc}", None, self.actor
                )
                self.orchestrator.fail_task(
                    tid, self.worker_id, f"Step {step.id} was rejected: {exc}"[:500],
                    "invalid_step", self.actor,
                )
                raise _Stop from exc
            except Exception as exc:
                if self._handle_transient(task, step, attempt, needs_approval, exc):
                    continue  # backoff elapsed; try again
                raise _Stop from exc

            self._record_success(task, step, spec, attempt, approval_id, outcome["result"])
            return

    def _handle_denied(
        self, task: TaskRecord, step: PlanStep, attempt: int,
        needs_approval: bool, reason: str,
    ) -> None:
        tid = task.id
        if self.registry.emergency_stopped:
            self.orchestrator.fail_step(tid, self.worker_id, step.id, reason, 0.0, self.actor)
            self.orchestrator.release(
                tid, self.worker_id, "Emergency stop active; the task is paused.",
                "task.paused_emergency_stop", self.actor,
            )
            return
        if needs_approval and attempt < step.max_attempts:
            # Expired, mismatched or already-used approval: ask for a fresh one.
            self.orchestrator.fail_step(tid, self.worker_id, step.id, reason, 0.0, self.actor)
            self.orchestrator.clear_step_approval(tid, step.id)
            self.orchestrator.pause_for_approval(tid, self.worker_id, step.id, self.actor)
            return
        self.orchestrator.fail_step(tid, self.worker_id, step.id, reason, None, self.actor)
        self.orchestrator.fail_task(
            tid, self.worker_id, f"Step {step.id} was denied by policy: {reason}"[:500],
            "policy_denied", self.actor,
        )

    def _handle_transient(
        self, task: TaskRecord, step: PlanStep, attempt: int, needs_approval: bool,
        exc: Exception,
    ) -> bool:
        """Return True when the step should be retried now, False when the task is parked."""
        tid = task.id
        error = f"{type(exc).__name__}: {exc}"
        if needs_approval:
            # The approval was consumed before the handler failed and the action may have
            # partly happened, so never retry automatically.
            self.orchestrator.fail_step(tid, self.worker_id, step.id, error, None, self.actor)
            self.orchestrator.require_attention(
                tid, self.worker_id,
                f"Step {step.id} failed after its one-time approval was used; "
                "an operator must decide whether to requeue it.",
                self.actor, {"step_id": step.id, "error": error[:200]},
            )
            return False
        if attempt >= step.max_attempts:
            self.orchestrator.fail_step(tid, self.worker_id, step.id, error, None, self.actor)
            self.orchestrator.require_attention(
                tid, self.worker_id,
                f"Step {step.id} failed after {attempt} attempts; moved to the dead-letter state.",
                self.actor, {"step_id": step.id, "error": error[:200]},
            )
            return False
        delay = min(
            self.settings.retry_base_seconds * (2 ** (attempt - 1)),
            self.settings.retry_cap_seconds,
        )
        self.orchestrator.fail_step(tid, self.worker_id, step.id, error, delay, self.actor)
        self._wait(task, delay)
        return True

    def _wait(self, task: TaskRecord, seconds: float) -> None:
        """Back off while keeping the lease alive and noticing cancellation."""
        remaining = seconds
        while remaining > 0:
            slice_seconds = min(LEASE_SLICE_SECONDS, remaining)
            self._sleep(slice_seconds)
            remaining -= slice_seconds
            self._ensure_owned(task)
            self.orchestrator.extend_lease(
                task.id, self.worker_id, self.settings.lease_seconds, self.actor
            )

    def _record_success(
        self, task: TaskRecord, step: PlanStep, spec: ToolSpec, attempt: int,
        approval_id: UUID | None, result: Any,
    ) -> None:
        passed, outcomes = evaluate_acceptance(step.acceptance, result)
        evidence = {
            "tool": spec.name,
            "tier": f"T{int(spec.tier)}",
            "attempt": attempt,
            "worker": self.worker_id,
            "arguments_sha256": digest(step.arguments),
            "result_sha256": digest(result),
            "approval_id": str(approval_id) if approval_id else None,
            "acceptance_passed": passed,
            "acceptance": outcomes,
            "completed_at": datetime.now(UTC).isoformat(),
        }
        if not passed:
            self.orchestrator.fail_step(
                task.id, self.worker_id, step.id, "Acceptance check failed", None, self.actor
            )
            self.orchestrator.fail_task(
                task.id, self.worker_id,
                f"Step {step.id} ran but failed its acceptance checks.",
                "acceptance_failed", self.actor,
                {"step_id": step.id, "evidence": evidence},
            )
            raise _Stop
        self.orchestrator.complete_step(
            task.id, self.worker_id, step.id, bounded_result(result), evidence, self.actor
        )

    # ------------------------------------------------------------------ verification

    def _verify_and_finish(self, task: TaskRecord, plan: Plan) -> None:
        self._ensure_owned(task)
        self.orchestrator.begin_verification(task.id, self.worker_id, self.actor)
        rows = {row["step_id"]: row for row in self.orchestrator.steps(task.id)}
        summary: list[dict[str, Any]] = []
        for step in plan.steps:
            row = rows.get(step.id)
            evidence: dict[str, Any] = (row or {}).get("evidence") or {}  # type: ignore[assignment]
            if row is None or row["status"] != "succeeded" or not evidence.get(
                "acceptance_passed"
            ):
                self.orchestrator.fail_task(
                    task.id, self.worker_id,
                    f"Verification failed: step {step.id} has no passing evidence.",
                    "verification_failed", self.actor,
                )
                return
            summary.append(
                {
                    "step_id": step.id,
                    "tool": evidence.get("tool"),
                    "result_sha256": evidence.get("result_sha256"),
                    "approval_id": evidence.get("approval_id"),
                }
            )
        self.orchestrator.complete_task(
            task.id, self.worker_id,
            {
                "steps_succeeded": len(summary),
                "steps": summary,
                "planner": plan.planner,
                "verified_at": datetime.now(UTC).isoformat(),
            },
            self.actor,
        )


class LocalWorker:
    """Runs a TaskRunner on a background thread (embedded in the API or standalone)."""

    def __init__(self, runner: TaskRunner, poll_seconds: float = 1.0) -> None:
        self.runner = runner
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name=f"jarvis-{self.runner.worker_id}", daemon=True
        )
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                processed = self.runner.run_next()
            except Exception:  # keep the worker alive; the task lease will recover state
                logger.exception("task runner iteration failed")
                processed = None
            if processed is None:
                self._stop.wait(self.poll_seconds)

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()
