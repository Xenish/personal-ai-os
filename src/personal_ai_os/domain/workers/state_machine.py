from personal_ai_os.domain.workers.types import WorkerState


class InvalidWorkerStateTransitionError(ValueError):
    def __init__(self, current_state: WorkerState, next_state: WorkerState) -> None:
        super().__init__(f"invalid worker state transition: {current_state} -> {next_state}")


WORKER_STATE_TRANSITIONS: dict[WorkerState, set[WorkerState]] = {
    WorkerState.PENDING_APPROVAL: {
        WorkerState.OFFLINE,
        WorkerState.DISABLED,
        WorkerState.REVOKED,
    },
    WorkerState.ONLINE: {
        WorkerState.BUSY,
        WorkerState.DRAINING,
        WorkerState.DEGRADED,
        WorkerState.OFFLINE,
        WorkerState.DISABLED,
        WorkerState.REVOKED,
    },
    WorkerState.BUSY: {
        WorkerState.ONLINE,
        WorkerState.DRAINING,
        WorkerState.DEGRADED,
        WorkerState.OFFLINE,
        WorkerState.DISABLED,
        WorkerState.REVOKED,
    },
    WorkerState.DRAINING: {
        WorkerState.BUSY,
        WorkerState.OFFLINE,
        WorkerState.DISABLED,
        WorkerState.REVOKED,
    },
    WorkerState.DEGRADED: {
        WorkerState.ONLINE,
        WorkerState.BUSY,
        WorkerState.DRAINING,
        WorkerState.OFFLINE,
        WorkerState.DISABLED,
        WorkerState.REVOKED,
    },
    WorkerState.OFFLINE: {WorkerState.ONLINE, WorkerState.DISABLED, WorkerState.REVOKED},
    WorkerState.DISABLED: set(),
    WorkerState.REVOKED: set(),
}


def ensure_valid_worker_state_transition(
    current_state: WorkerState,
    next_state: WorkerState,
) -> None:
    if next_state not in WORKER_STATE_TRANSITIONS[current_state]:
        raise InvalidWorkerStateTransitionError(current_state, next_state)
