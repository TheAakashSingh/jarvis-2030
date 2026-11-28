"""Task lifecycle state machine.

Blueprint 5.6 names the flow QUEUED -> PLANNING -> AWAITING_APPROVAL -> READY -> RUNNING
-> SUCCEEDED with FAILED, CANCELLED, EXPIRED and REQUIRES_ATTENTION as terminal states.
`ACCEPTED`/`PLANNING` is the queued state here (the `/v1` contract already exposes
`planning` for a freshly accepted task), so the names map as:

    QUEUED -> planning     READY -> ready     (all other names are identical)

Every status change goes through `assert_transition`; anything not listed is rejected.
"""
from jarvis_core.schemas import TaskStatus

S = TaskStatus

TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    S.ACCEPTED: frozenset({S.PLANNING, S.CANCELLED}),
    S.PLANNING: frozenset({S.RUNNING, S.FAILED, S.EXPIRED, S.CANCELLED}),
    S.READY: frozenset({S.RUNNING, S.FAILED, S.EXPIRED, S.CANCELLED}),
    S.RUNNING: frozenset(
        {
            S.RUNNING,  # lease reclaimed after a worker crash
            S.READY,  # paused (emergency stop) or released back to the queue
            S.AWAITING_APPROVAL,
            S.VERIFYING,
            S.SUCCEEDED,
            S.FAILED,
            S.EXPIRED,
            S.CANCELLED,
            S.REQUIRES_ATTENTION,
        }
    ),
    S.AWAITING_APPROVAL: frozenset(
        {S.READY, S.CANCELLED, S.EXPIRED, S.FAILED, S.REQUIRES_ATTENTION}
    ),
    S.VERIFYING: frozenset({S.SUCCEEDED, S.FAILED, S.REQUIRES_ATTENTION, S.CANCELLED}),
    S.SUCCEEDED: frozenset(),
    S.FAILED: frozenset(),
    S.CANCELLED: frozenset(),
    S.EXPIRED: frozenset(),
    # Dead-letter: only an operator may requeue or discard it.
    S.REQUIRES_ATTENTION: frozenset({S.READY, S.CANCELLED}),
}

TERMINAL: frozenset[TaskStatus] = frozenset(
    {S.SUCCEEDED, S.FAILED, S.CANCELLED, S.EXPIRED}
)
CLAIMABLE: frozenset[TaskStatus] = frozenset({S.PLANNING, S.READY})
CANCELLABLE: frozenset[TaskStatus] = frozenset(
    {S.ACCEPTED, S.PLANNING, S.READY, S.RUNNING, S.AWAITING_APPROVAL, S.VERIFYING,
     S.REQUIRES_ATTENTION}
)


class InvalidTransition(ValueError):
    """A status change that the lifecycle does not allow."""


def assert_transition(current: TaskStatus, target: TaskStatus) -> None:
    if target not in TRANSITIONS[current]:
        raise InvalidTransition(f"Task cannot move from {current.value} to {target.value}")


def is_terminal(status: TaskStatus) -> bool:
    return status in TERMINAL
