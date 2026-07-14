from personal_ai_os.domain.jobs.types import JobAttemptState, JobState


class InvalidJobStateTransitionError(ValueError):
    def __init__(self, current_state: JobState, next_state: JobState) -> None:
        super().__init__(f"invalid job state transition: {current_state} -> {next_state}")


class InvalidJobAttemptStateTransitionError(ValueError):
    def __init__(self, current_state: JobAttemptState, next_state: JobAttemptState) -> None:
        super().__init__(f"invalid job attempt state transition: {current_state} -> {next_state}")


JOB_STATE_TRANSITIONS: dict[JobState, set[JobState]] = {
    JobState.CREATED: {JobState.QUEUED, JobState.CANCELLED},
    JobState.QUEUED: {
        JobState.ASSIGNED,
        JobState.RUNNING,
        JobState.WAITING_APPROVAL,
        JobState.CANCELLED,
    },
    JobState.ASSIGNED: {
        JobState.RUNNING,
        JobState.INTERRUPTED,
        JobState.RETRYING,
        JobState.CANCELLED,
    },
    JobState.RUNNING: {
        JobState.COMPLETED,
        JobState.FAILED,
        JobState.INTERRUPTED,
        JobState.RETRYING,
    },
    JobState.COMPLETED: set(),
    JobState.FAILED: set(),
    JobState.INTERRUPTED: {JobState.RETRYING, JobState.FAILED, JobState.CANCELLED},
    JobState.RETRYING: {JobState.QUEUED, JobState.FAILED, JobState.CANCELLED},
    JobState.WAITING_APPROVAL: {JobState.QUEUED, JobState.CANCELLED},
    JobState.CANCELLED: set(),
}

JOB_ATTEMPT_STATE_TRANSITIONS: dict[JobAttemptState, set[JobAttemptState]] = {
    JobAttemptState.CREATED: {JobAttemptState.ASSIGNED, JobAttemptState.CANCELLED},
    JobAttemptState.ASSIGNED: {
        JobAttemptState.RUNNING,
        JobAttemptState.COMPLETED,
        JobAttemptState.FAILED,
        JobAttemptState.INTERRUPTED,
        JobAttemptState.EXPIRED,
        JobAttemptState.CANCELLED,
    },
    JobAttemptState.RUNNING: {
        JobAttemptState.COMPLETED,
        JobAttemptState.FAILED,
        JobAttemptState.INTERRUPTED,
        JobAttemptState.EXPIRED,
    },
    JobAttemptState.COMPLETED: set(),
    JobAttemptState.FAILED: set(),
    JobAttemptState.INTERRUPTED: set(),
    JobAttemptState.EXPIRED: set(),
    JobAttemptState.CANCELLED: set(),
}


def ensure_valid_job_state_transition(current_state: JobState, next_state: JobState) -> None:
    if next_state not in JOB_STATE_TRANSITIONS[current_state]:
        raise InvalidJobStateTransitionError(current_state, next_state)


def ensure_valid_job_attempt_state_transition(
    current_state: JobAttemptState,
    next_state: JobAttemptState,
) -> None:
    if next_state not in JOB_ATTEMPT_STATE_TRANSITIONS[current_state]:
        raise InvalidJobAttemptStateTransitionError(current_state, next_state)
