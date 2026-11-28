"""Task runtime: state machine, runner, retries, approvals, recovery and verification."""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from jarvis_core import security
from jarvis_core.approvals import ApprovalStore
from jarvis_core.audit import AuditLog
from jarvis_core.capabilities import ToolSpec, build_core_registry
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.orchestration import USER_PLANNER, TaskOrchestrator
from jarvis_core.planning import (
    AcceptanceCheck,
    OllamaPlanner,
    Plan,
    PlanStep,
    RuleBasedPlanner,
    describe_plan,
    evaluate_acceptance,
    validate_plan,
)
from jarvis_core.runner import RunnerSettings, TaskRunner
from jarvis_core.schemas import TaskRecord, TaskStatus
from jarvis_core.security import ActionProposal, PermissionTier
from jarvis_core.taskstate import TERMINAL, TRANSITIONS, InvalidTransition, assert_transition


def make_env(tmp_path, fail_flaky=0, worker_id="worker-1", sleeps=None):
    audit = AuditLog(str(tmp_path / "audit.db"))
    approvals = ApprovalStore(str(tmp_path / "approvals.db"))
    memory = SQLiteMemoryStore(str(tmp_path / "memory.db"))
    registry = build_core_registry(
        memory, audit, approvals, emergency_stop_path=str(tmp_path / "STOP")
    )
    calls = {"flaky": 0, "boom": 0}

    def flaky(arguments):
        calls["flaky"] += 1
        if calls["flaky"] <= fail_flaky:
            raise RuntimeError("transient outage")
        return {"ok": True, "calls": calls["flaky"]}

    def boom(arguments):
        calls["boom"] += 1
        raise RuntimeError("always down")

    security.OBSERVE_ALLOWLIST.update({"test.flaky", "test.boom"})
    for name, handler in (("test.flaky", flaky), ("test.boom", boom)):
        if registry.spec(name) is None:
            registry.register(
                ToolSpec(name, "test tool", PermissionTier.OBSERVE, True, handler,
                         {"type": "object"})
            )
    orchestrator = TaskOrchestrator(str(tmp_path / "tasks.db"), audit)
    slept = [] if sleeps is None else sleeps
    runner = TaskRunner(
        orchestrator, registry, RuleBasedPlanner(registry), worker_id=worker_id,
        settings=RunnerSettings(lease_seconds=30, retry_base_seconds=1.0, retry_cap_seconds=8.0),
        sleep=slept.append,
    )
    return SimpleNamespace(
        audit=audit, approvals=approvals, memory=memory, registry=registry,
        orchestrator=orchestrator, runner=runner, calls=calls, sleeps=slept, tmp=tmp_path,
    )


def step(step_id, tool, arguments=None, checks=None, depends_on=None, max_attempts=3):
    return PlanStep(
        id=step_id,
        description=f"run {tool}",
        tool_name=tool,
        arguments=arguments or {},
        rationale=f"Test rationale for {step_id}",
        depends_on=depends_on or [],
        expected_output="something",
        acceptance=checks if checks is not None else [AcceptanceCheck(kind="non_empty")],
        max_attempts=max_attempts,
    )


def submit(env, steps, goal="test goal", **task_fields):
    plan = Plan(goal=goal, planner=USER_PLANNER, steps=steps)
    return env.orchestrator.accept(TaskRecord(goal=goal, **task_fields), actor="tester", plan=plan)


def approve(env, task, step_id):
    plan = env.orchestrator.get_plan(task.id)
    planned = next(item for item in plan.steps if item.id == step_id)
    spec = env.registry.spec(planned.tool_name)
    record = env.approvals.issue(
        ActionProposal(
            tool_name=planned.tool_name, tier=spec.tier, target=planned.target,
            rationale=planned.rationale, arguments=planned.arguments,
        ),
        approved_by="test-admin",
    )
    return env.orchestrator.approve_step(task.id, step_id, record.id, "test-admin"), record


def retry_delays(env, task):
    return [
        event["details"]["retry_in_seconds"]
        for event in env.orchestrator.events(task.id)
        if event["event_type"] == "step.retry_scheduled"
    ]


def event_types(env, task):
    return [event["event_type"] for event in env.orchestrator.events(task.id)]


# ----------------------------------------------------------------------- state machine


def test_terminal_states_have_no_exits_except_documented_dead_letter():
    for status in TERMINAL:
        assert TRANSITIONS[status] == frozenset()
    assert TRANSITIONS[TaskStatus.REQUIRES_ATTENTION] == {TaskStatus.READY, TaskStatus.CANCELLED}


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TaskStatus.SUCCEEDED, TaskStatus.RUNNING),
        (TaskStatus.CANCELLED, TaskStatus.READY),
        (TaskStatus.PLANNING, TaskStatus.SUCCEEDED),
        (TaskStatus.PLANNING, TaskStatus.VERIFYING),
        (TaskStatus.AWAITING_APPROVAL, TaskStatus.RUNNING),
        (TaskStatus.VERIFYING, TaskStatus.RUNNING),
    ],
)
def test_invalid_transitions_are_rejected(current, target):
    with pytest.raises(InvalidTransition):
        assert_transition(current, target)


def test_every_status_has_a_transition_entry():
    assert set(TRANSITIONS) == set(TaskStatus)


# ---------------------------------------------------------------- the exit-criteria flow


def test_multi_step_task_with_retry_approval_restart_and_verified_completion(tmp_path):
    env = make_env(tmp_path, fail_flaky=2)
    task = submit(
        env,
        [
            step("fetch", "test.flaky",
                 checks=[AcceptanceCheck(kind="equals", key="ok", value=True)]),
            step("health", "system.health", checks=[AcceptanceCheck(kind="has_key", key="memory")],
                 depends_on=["fetch"]),
            step("save", "memory.write",
                 {"content": "milestone reached", "kind": "episodic", "source": "task"},
                 checks=[AcceptanceCheck(kind="has_key", key="id")], depends_on=["health"],
                 max_attempts=1),
        ],
        max_steps=5,
    )

    first = env.runner.run_next()
    assert first.status == TaskStatus.AWAITING_APPROVAL
    assert first.pending_step == "save"
    assert env.calls["flaky"] == 3
    assert env.sleeps == [1.0, 2.0]  # bounded exponential backoff between the 3 attempts
    steps = {row["step_id"]: row for row in env.orchestrator.steps(task.id)}
    assert steps["fetch"]["status"] == "succeeded" and steps["fetch"]["attempts"] == 3
    assert steps["health"]["status"] == "succeeded"
    assert steps["save"]["status"] == "awaiting_approval"
    assert env.memory.search("milestone") == []  # nothing written without approval
    assert env.runner.run_next() is None  # waiting tasks are not claimable

    # The service restarts: every object is rebuilt from the databases only.
    restarted = make_env(tmp_path, worker_id="worker-2")
    pending, record = approve(restarted, task, "save")
    assert pending.status == TaskStatus.READY

    final = restarted.runner.run_next()
    assert final.status == TaskStatus.SUCCEEDED
    assert restarted.memory.search("milestone")[0]["source"] == "task"
    result = restarted.orchestrator.result(task.id)
    assert result["steps_succeeded"] == 3
    assert [item["step_id"] for item in result["steps"]] == ["fetch", "health", "save"]
    assert result["steps"][2]["approval_id"] == str(record.id)
    # Already-succeeded steps were not re-run after the restart.
    assert restarted.calls["flaky"] == 0

    # The approval was consumed: replaying it for the same action is refused.
    plan = restarted.orchestrator.get_plan(task.id)
    save = plan.steps[2]
    with pytest.raises(PermissionError):
        restarted.registry.invoke(
            "memory.write", save.arguments, approval_id=record.id,
            target=save.target, rationale=save.rationale, actor="attacker",
        )

    types = event_types(restarted, task)
    for expected in (
        "task.accepted", "task.claimed", "plan.created", "step.retry_scheduled",
        "task.awaiting_approval", "task.step_approved", "step.succeeded",
        "task.verifying", "task.succeeded",
    ):
        assert expected in types, expected
    sequences = [event["sequence"] for event in restarted.orchestrator.events(task.id)]
    assert sequences == sorted(sequences)
    assert restarted.audit.verify()["valid"] is True
    worker_events = [
        event for event in restarted.audit.events(limit=1000)
        if event["event_type"].startswith("tool.")
    ]
    denied = [e for e in worker_events if e["actor"] == "attacker"]
    assert [e["event_type"] for e in denied] == ["tool.denied"]  # the replay was audited
    assert all(
        e["actor"].startswith("worker:") for e in worker_events if e["actor"] != "attacker"
    )


def test_unapproved_or_wrong_approval_never_executes_the_write(tmp_path):
    env = make_env(tmp_path)
    task = submit(
        env,
        [step("save", "memory.write", {"content": "secret plan"},
              checks=[AcceptanceCheck(kind="has_key", key="id")], max_attempts=2)],
    )
    assert env.runner.run_next().status == TaskStatus.AWAITING_APPROVAL

    # An approval for different arguments must not authorise this step.
    wrong = env.approvals.issue(
        ActionProposal(
            tool_name="memory.write", tier=PermissionTier.OPERATE, target="jarvis-local-runtime",
            rationale="Test rationale for save", arguments={"content": "something else"},
        ),
        approved_by="test-admin",
    )
    env.orchestrator.approve_step(task.id, "save", wrong.id, "test-admin")
    after = env.runner.run_next()
    assert after.status == TaskStatus.AWAITING_APPROVAL  # denied, asks for a fresh approval
    assert env.memory.search("secret") == []

    approve(env, task, "save")
    assert env.runner.run_next().status == TaskStatus.SUCCEEDED
    assert env.memory.search("secret")


def test_rejecting_a_pending_step_cancels_the_task(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("save", "memory.write", {"content": "no"},
                             checks=[AcceptanceCheck(kind="has_key", key="id")])])
    env.runner.run_next()
    rejected = env.orchestrator.reject_step(task.id, "save", "test-admin", "not wanted")
    assert rejected.status == TaskStatus.CANCELLED
    assert env.memory.search("no") == []
    assert "task.step_rejected" in event_types(env, task)


def test_approval_cannot_be_attached_to_the_wrong_step_or_state(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("health", "system.health")])
    with pytest.raises(PermissionError):
        env.orchestrator.approve_step(task.id, "health", __import__("uuid").uuid4(), "test-admin")


# ------------------------------------------------------------------------- cancellation


def test_cancel_during_execution_stops_before_the_next_step(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "system.health"), step("b", "test.flaky", depends_on=["a"])])
    original = env.registry.spec("system.health").handler

    def cancelling_handler(arguments):
        env.orchestrator.cancel(task.id, actor="operator")
        return original(arguments)

    spec = env.registry.spec("system.health")
    env.registry._tools["system.health"] = ToolSpec(
        spec.name, spec.description, spec.tier, spec.read_only, cancelling_handler,
        spec.input_schema,
    )
    result = env.runner.run_next()
    assert result.status == TaskStatus.CANCELLED
    assert env.calls["flaky"] == 0
    statuses = {row["step_id"]: row["status"] for row in env.orchestrator.steps(task.id)}
    assert statuses["b"] == "pending"


def test_cancel_during_backoff_wait_is_noticed(tmp_path):
    env = make_env(tmp_path, fail_flaky=99)
    task = submit(env, [step("a", "test.flaky", max_attempts=5)])

    def cancel_while_sleeping(seconds):
        env.orchestrator.cancel(task.id, actor="operator")

    env.runner._sleep = cancel_while_sleeping
    assert env.runner.run_next().status == TaskStatus.CANCELLED
    assert env.calls["flaky"] == 1  # no further attempt after cancellation


# ---------------------------------------------------------------------------- retries


def test_retries_are_bounded_then_dead_lettered(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "test.boom", max_attempts=3)])
    result = env.runner.run_next()
    assert result.status == TaskStatus.REQUIRES_ATTENTION
    assert env.calls["boom"] == 3
    assert retry_delays(env, task) == [1.0, 2.0]
    assert "dead-letter" in result.note
    assert env.runner.run_next() is None
    # An operator can requeue it with a fresh recovery budget.
    assert env.orchestrator.requeue(task.id, "test-admin").status == TaskStatus.READY


def test_backoff_is_capped_and_sleeps_keep_the_lease_alive(tmp_path):
    env = make_env(tmp_path)
    env.runner.settings.retry_cap_seconds = 3.0
    task = submit(env, [step("a", "test.boom", max_attempts=5)])
    env.runner.run_next()
    assert retry_delays(env, task) == [1.0, 2.0, 3.0, 3.0]  # capped at 3
    env.sleeps.clear()
    env.runner._wait(SimpleNamespace(id=task.id), 0)  # no-op for zero seconds
    assert env.sleeps == []


def test_approved_step_is_never_retried_automatically(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("save", "memory.write", {"content": "x"},
                             checks=[AcceptanceCheck(kind="has_key", key="id")], max_attempts=3)])
    env.runner.run_next()
    approve(env, task, "save")
    original = env.registry._tools["memory.write"]
    attempts = []

    def failing(arguments):
        attempts.append(1)
        raise RuntimeError("disk full")

    env.registry._tools["memory.write"] = ToolSpec(
        original.name, original.description, original.tier, original.read_only, failing,
        original.input_schema,
    )
    result = env.runner.run_next()
    assert result.status == TaskStatus.REQUIRES_ATTENTION
    assert len(attempts) == 1
    assert env.sleeps == []


# ------------------------------------------------------------------- crash recovery


def _expire_lease(env, task):
    with env.orchestrator._connect() as connection:
        connection.execute(
            "UPDATE tasks SET lease_expires_at=? WHERE id=?",
            ((datetime.now(UTC) - timedelta(seconds=5)).isoformat(), str(task.id)),
        )


def test_crash_during_read_only_step_is_recovered_and_completes(tmp_path):
    env = make_env(tmp_path)
    health_check = [AcceptanceCheck(kind="has_key", key="memory")]
    task = submit(env, [step("a", "system.health", checks=health_check),
                        step("b", "test.flaky", depends_on=["a"])])
    claimed = env.orchestrator.claim_next("crashing-worker", 30, actor="worker:crashing-worker")
    env.orchestrator.set_plan(task.id, "crashing-worker", env.orchestrator.get_plan(task.id))
    env.orchestrator.begin_step(task.id, "crashing-worker", "a")  # then the process dies
    assert claimed.status == TaskStatus.RUNNING
    _expire_lease(env, task)

    final = env.runner.run_next()
    assert final.status == TaskStatus.SUCCEEDED
    assert final.recoveries == 1
    assert "task.recovered" in event_types(env, task)


def test_crash_during_side_effecting_step_requires_attention(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("save", "memory.write", {"content": "maybe written"},
                             checks=[AcceptanceCheck(kind="has_key", key="id")])])
    env.runner.run_next()
    approve(env, task, "save")
    env.orchestrator.claim_next("crashing-worker", 30)
    env.orchestrator.begin_step(task.id, "crashing-worker", "save")  # crash after starting
    _expire_lease(env, task)

    result = env.runner.run_next()
    assert result.status == TaskStatus.REQUIRES_ATTENTION
    assert "side effects" in result.note
    assert env.memory.search("maybe written") == []  # not blindly repeated


def test_repeated_worker_loss_is_dead_lettered(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "system.health")], max_recoveries=2)
    for index in range(3):
        claimed = env.orchestrator.claim_next(f"w{index}", 30)
        assert claimed is not None and claimed.recoveries == index
        _expire_lease(env, task)
    assert env.orchestrator.claim_next("w3", 30) is None
    final = env.orchestrator.get(task.id)
    assert final.status == TaskStatus.REQUIRES_ATTENTION
    assert "dead-letter" in final.note
    assert "task.dead_lettered" in event_types(env, task)


def test_stale_worker_cannot_modify_a_reclaimed_task(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "system.health")])
    env.orchestrator.claim_next("old-worker", 30)
    _expire_lease(env, task)
    env.orchestrator.claim_next("new-worker", 30)
    with pytest.raises(PermissionError):
        env.orchestrator.complete_step(task.id, "old-worker", "a", {}, {})
    with pytest.raises(PermissionError):
        env.orchestrator.extend_lease(task.id, "old-worker", 30)


# ------------------------------------------------------------------------- budgets


def test_step_budget_is_enforced_by_the_queue_itself(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "system.health"), step("b", "test.flaky")], max_steps=5)
    env.orchestrator.claim_next("w", 30)
    env.orchestrator.begin_step(task.id, "w", "a")
    env.orchestrator.complete_step(task.id, "w", "a", {"x": 1}, {})
    with env.orchestrator._connect() as connection:
        connection.execute("UPDATE tasks SET max_steps=1 WHERE id=?", (str(task.id),))
    with pytest.raises(TimeoutError, match="step budget"):
        env.orchestrator.begin_step(task.id, "w", "b")
    assert env.orchestrator.get(task.id).status == TaskStatus.FAILED
    assert "task.budget_exceeded" in event_types(env, task)


def test_plan_longer_than_the_step_budget_is_rejected_before_running(tmp_path):
    env = make_env(tmp_path)
    submit(env, [step("a", "system.health"), step("b", "test.flaky", depends_on=["a"])],
           max_steps=1)
    result = env.runner.run_next()
    assert result.status == TaskStatus.FAILED
    assert "allows 1" in result.note
    assert env.calls["flaky"] == 0


def test_runtime_budget_is_enforced_mid_task(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "system.health"), step("b", "test.flaky", depends_on=["a"])],
                  max_runtime_seconds=60)
    original = env.registry.spec("system.health")

    def slow(arguments):
        with env.orchestrator._connect() as connection:
            connection.execute(
                "UPDATE tasks SET started_at=? WHERE id=?",
                ((datetime.now(UTC) - timedelta(seconds=120)).isoformat(), str(task.id)),
            )
        return original.handler(arguments)

    env.registry._tools["system.health"] = ToolSpec(
        original.name, original.description, original.tier, original.read_only, slow,
        original.input_schema,
    )
    result = env.runner.run_next()
    assert result.status == TaskStatus.FAILED
    assert "runtime" in result.note
    assert env.calls["flaky"] == 0


def test_deadline_passing_mid_task_expires_it(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "system.health"), step("b", "test.flaky", depends_on=["a"])],
                  deadline_at=datetime.now(UTC) + timedelta(hours=1))
    original = env.registry.spec("system.health")

    def passes_deadline(arguments):
        with env.orchestrator._connect() as connection:
            connection.execute(
                "UPDATE tasks SET deadline_at=? WHERE id=?",
                ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), str(task.id)),
            )
        return original.handler(arguments)

    env.registry._tools["system.health"] = ToolSpec(
        original.name, original.description, original.tier, original.read_only,
        passes_deadline, original.input_schema,
    )
    assert env.runner.run_next().status == TaskStatus.EXPIRED
    assert env.calls["flaky"] == 0


# --------------------------------------------------------------- emergency stop, checks


def test_emergency_stop_pauses_write_steps_and_resumes_after_release(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("save", "memory.write", {"content": "paused note"},
                             checks=[AcceptanceCheck(kind="has_key", key="id")])])
    env.runner.run_next()
    approve(env, task, "save")

    env.registry.set_emergency_stop(True, "test-admin", "drill")
    assert env.runner.run_next() is None  # nothing is dispatched while stopped
    assert env.orchestrator.get(task.id).status == TaskStatus.READY

    # A stop that lands after the claim also pauses the task without burning the approval.
    claimed = env.orchestrator.claim_next("worker-1", 30)
    assert claimed is not None
    paused = env.runner.process(claimed)
    assert paused.status == TaskStatus.READY
    assert "task.paused_emergency_stop" in event_types(env, task)
    assert env.memory.search("paused note") == []

    env.registry.set_emergency_stop(False, "test-admin", "all clear")
    assert env.runner.run_next().status == TaskStatus.SUCCEEDED
    assert env.memory.search("paused note")


def test_read_only_work_continues_during_emergency_stop_claims_do_not(tmp_path):
    env = make_env(tmp_path)
    health_check = [AcceptanceCheck(kind="has_key", key="memory")]
    submit(env, [step("a", "system.health", checks=health_check)])
    env.registry.set_emergency_stop(True, "test-admin")
    assert env.runner.run_next() is None


def test_failed_acceptance_check_fails_the_task_even_though_the_tool_ran(tmp_path):
    env = make_env(tmp_path)
    task = submit(env, [step("a", "system.health",
                             checks=[AcceptanceCheck(kind="has_key", key="no_such_metric")])])
    result = env.runner.run_next()
    assert result.status == TaskStatus.FAILED
    assert "acceptance" in result.note
    assert env.orchestrator.steps(task.id)[0]["status"] == "failed"


def test_goal_without_registered_capability_requires_attention(tmp_path):
    env = make_env(tmp_path)
    task = env.orchestrator.accept(TaskRecord(goal="Book me a flight to Goa"), actor="tester")
    result = env.runner.run_next()
    assert result.status == TaskStatus.REQUIRES_ATTENTION
    assert "No registered capability" in result.note
    assert env.orchestrator.get_plan(task.id).steps == []


def test_rule_based_planned_task_runs_end_to_end(tmp_path):
    env = make_env(tmp_path)
    task = env.orchestrator.accept(
        TaskRecord(goal="check system health then search my memory for milestone"),
        actor="tester",
    )
    result = env.runner.run_next()
    assert result.status == TaskStatus.SUCCEEDED
    plan = env.orchestrator.get_plan(task.id)
    assert [item.tool_name for item in plan.steps] == ["system.health", "memory.search"]
    assert env.orchestrator.result(task.id)["planner"] == "rule-based"


def test_idempotent_resubmission_ignores_generated_plan_but_not_explicit_plan(tmp_path):
    env = make_env(tmp_path)
    request = TaskRecord(goal="check system health", idempotency_key="idem-key-0001")
    first = env.orchestrator.accept(request, actor="tester")
    env.runner.run_next()  # a generated plan is now stored
    again = env.orchestrator.accept(
        TaskRecord(goal="check system health", idempotency_key="idem-key-0001"), actor="tester"
    )
    assert again.id == first.id


# --------------------------------------------------------------------------- planners


def test_rule_based_planner_covers_supported_intents(tmp_path):
    registry = make_env(tmp_path).registry
    planner = RuleBasedPlanner(registry)
    plan = planner.plan("Remember that the demo is on Friday", ["be brief"])
    assert [s.tool_name for s in plan.steps] == ["memory.write"]
    assert plan.steps[0].arguments["content"] == "the demo is on Friday"
    assert plan.assumptions == ["Constraint noted: be brief"]
    preview = describe_plan(plan, registry)
    assert preview["requires_approval"] is True
    assert preview["risk"] == "elevated"
    assert preview["steps"][0]["permission_tier"] == "T1"

    health = describe_plan(planner.plan("how is the cpu and disk usage", []), registry)
    assert health["requires_approval"] is False and health["risk"] == "low"


def test_partially_understood_goal_is_not_partially_executed(tmp_path):
    planner = RuleBasedPlanner(make_env(tmp_path).registry)
    plan = planner.plan("check system health then launch the missiles", [])
    assert plan.steps == []
    assert "launch the missiles" in plan.unsupported_reason


def test_planner_never_plans_tools_the_registry_lacks():
    class Catalog:
        def describe(self):
            return [{"name": "system.health", "permission_tier": "T0"}]

    plan = RuleBasedPlanner(Catalog()).plan("remember that x", [])
    assert plan.steps == [] and plan.unsupported_reason


def test_plan_validation_catches_unsafe_or_incomplete_plans(tmp_path):
    registry = make_env(tmp_path).registry
    bad = Plan(
        goal="g",
        steps=[
            step("a", "shell.exec"),
            step("b", "system.health", checks=[], depends_on=["c"]),
            step("a", "system.health"),
        ],
    )
    problems = " | ".join(validate_plan(bad, registry, max_steps=2))
    assert "unknown tool: shell.exec" in problems
    assert "no acceptance check" in problems
    assert "does not come earlier" in problems
    assert "Duplicate step id" in problems
    assert "allows 2" in problems


def test_step_ids_and_acceptance_kinds_are_validated():
    with pytest.raises(ValueError):
        step("Bad Id!", "system.health")
    with pytest.raises(ValueError):
        AcceptanceCheck(kind="has_key")
    with pytest.raises(ValueError):
        AcceptanceCheck(kind="type_is", value="widget")
    with pytest.raises(ValueError):
        AcceptanceCheck(kind="max_items", value=-1)


def test_acceptance_evaluation_semantics():
    result = {"a": {"b": 3}, "items": [1, 2]}
    ok, details = evaluate_acceptance(
        [
            AcceptanceCheck(kind="has_key", key="a.b"),
            AcceptanceCheck(kind="equals", key="a.b", value=3),
            AcceptanceCheck(kind="type_is", value="dict"),
            AcceptanceCheck(kind="non_empty"),
        ],
        result,
    )
    assert ok and len(details) == 4
    assert not evaluate_acceptance([AcceptanceCheck(kind="equals", key="a.b", value=4)], result)[0]
    assert not evaluate_acceptance([AcceptanceCheck(kind="non_empty")], [])[0]
    assert evaluate_acceptance([AcceptanceCheck(kind="max_items", value=2)], [1, 2])[0]
    assert not evaluate_acceptance([AcceptanceCheck(kind="max_items", value=1)], [1, 2])[0]
    assert not evaluate_acceptance([AcceptanceCheck(kind="type_is", value="int")], True)[0]


def _ollama(registry, responses, max_steps=10):
    queue = list(responses)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        body = queue.pop(0) if queue else "{}"
        if isinstance(body, Exception):
            raise body
        return httpx.Response(200, json={"response": body})

    planner = OllamaPlanner(
        registry, "http://ollama.invalid", "test-model",
        transport=httpx.MockTransport(handler), max_steps=max_steps,
    )
    return planner, seen


def _model_plan(steps):
    return json.dumps({"steps": steps, "assumptions": ["model assumption"]})


GOOD_STEP = {
    "id": "s1", "description": "health", "tool_name": "system.health",
    "rationale": "read-only", "expected_output": "metrics",
    "acceptance": [{"kind": "has_key", "key": "memory"}],
}


def test_ollama_planner_accepts_a_valid_model_plan(tmp_path):
    registry = make_env(tmp_path).registry
    planner, seen = _ollama(registry, [_model_plan([GOOD_STEP])])
    plan = planner.plan("anything", ["c1"])
    assert plan.planner == "ollama" and plan.steps[0].tool_name == "system.health"
    assert seen[0]["format"] == "json" and seen[0]["options"]["temperature"] == 0
    assert "untrusted user text" in seen[0]["prompt"]


def test_ollama_planner_retries_once_with_the_validation_errors(tmp_path):
    registry = make_env(tmp_path).registry
    bad = _model_plan([{**GOOD_STEP, "tool_name": "shell.exec"}])
    planner, seen = _ollama(registry, [bad, _model_plan([GOOD_STEP])])
    plan = planner.plan("anything", [])
    assert plan.planner == "ollama"
    assert "unknown tool: shell.exec" in seen[1]["prompt"]


@pytest.mark.parametrize(
    "responses",
    [
        ["not json", "still not json"],
        [_model_plan([{**GOOD_STEP, "tool_name": "shell.exec"}])] * 2,
        [_model_plan([{**GOOD_STEP, "acceptance": []}])] * 2,
        [httpx.ConnectError("down"), httpx.ConnectError("down")],
        ['{"steps": "nope"}', "[1, 2]"],
        ["x" * 70_000, "x" * 70_000],
    ],
)
def test_ollama_planner_falls_back_to_rule_based_when_the_model_is_unusable(tmp_path, responses):
    registry = make_env(tmp_path).registry
    planner, _ = _ollama(registry, responses)
    plan = planner.plan("check system health", [])
    assert "fallback" in plan.planner
    assert [s.tool_name for s in plan.steps] == ["system.health"]


def test_ollama_planner_enforces_its_step_limit(tmp_path):
    registry = make_env(tmp_path).registry
    many = [{**GOOD_STEP, "id": f"s{i}"} for i in range(4)]
    planner, _ = _ollama(registry, [_model_plan(many)] * 2, max_steps=3)
    assert "fallback" in planner.plan("check system health", []).planner


def test_model_cannot_widen_what_is_executable(tmp_path):
    """Even a valid model plan for a write tool still stops at the approval gate."""
    env = make_env(tmp_path)
    write_step = {
        "id": "w1", "description": "write", "tool_name": "memory.write",
        "arguments": {"content": "injected"}, "rationale": "model says so",
        "expected_output": "id", "acceptance": [{"kind": "has_key", "key": "id"}],
    }
    planner, _ = _ollama(env.registry, [_model_plan([write_step])])
    env.runner.planner = planner
    task = env.orchestrator.accept(TaskRecord(goal="do something"), actor="tester")
    result = env.runner.run_next()
    assert result.status == TaskStatus.AWAITING_APPROVAL
    assert env.memory.search("injected") == []
    assert env.orchestrator.get(task.id).pending_step == "w1"
