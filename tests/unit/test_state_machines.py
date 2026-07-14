import pytest

from personal_ai_os.domain.jobs.state_machine import (
    InvalidJobAttemptStateTransitionError,
    InvalidJobStateTransitionError,
    ensure_valid_job_attempt_state_transition,
    ensure_valid_job_state_transition,
)
from personal_ai_os.domain.jobs.types import JobAttemptState, JobState
from personal_ai_os.domain.workers.state_machine import (
    InvalidWorkerStateTransitionError,
    ensure_valid_worker_state_transition,
)
from personal_ai_os.domain.workers.types import WorkerState


def test_worker_state_transition_accepts_online_to_busy() -> None:
    ensure_valid_worker_state_transition(WorkerState.ONLINE, WorkerState.BUSY)


def test_worker_state_transition_accepts_pending_approval_to_offline() -> None:
    ensure_valid_worker_state_transition(WorkerState.PENDING_APPROVAL, WorkerState.OFFLINE)


def test_worker_state_transition_accepts_offline_to_online() -> None:
    ensure_valid_worker_state_transition(WorkerState.OFFLINE, WorkerState.ONLINE)


def test_worker_state_transition_rejects_draining_to_online() -> None:
    with pytest.raises(InvalidWorkerStateTransitionError):
        ensure_valid_worker_state_transition(WorkerState.DRAINING, WorkerState.ONLINE)


def test_worker_state_transition_rejects_revoked_to_online() -> None:
    with pytest.raises(InvalidWorkerStateTransitionError):
        ensure_valid_worker_state_transition(WorkerState.REVOKED, WorkerState.ONLINE)


def test_job_state_transition_accepts_interrupted_to_retrying() -> None:
    ensure_valid_job_state_transition(JobState.INTERRUPTED, JobState.RETRYING)


def test_job_state_transition_rejects_completed_to_running() -> None:
    with pytest.raises(InvalidJobStateTransitionError):
        ensure_valid_job_state_transition(JobState.COMPLETED, JobState.RUNNING)


def test_job_state_transition_accepts_queued_to_running() -> None:
    ensure_valid_job_state_transition(JobState.QUEUED, JobState.RUNNING)


def test_job_state_transition_accepts_running_to_completed() -> None:
    ensure_valid_job_state_transition(JobState.RUNNING, JobState.COMPLETED)


def test_job_state_transition_accepts_running_to_failed() -> None:
    ensure_valid_job_state_transition(JobState.RUNNING, JobState.FAILED)


def test_job_attempt_state_transition_accepts_created_to_assigned() -> None:
    ensure_valid_job_attempt_state_transition(JobAttemptState.CREATED, JobAttemptState.ASSIGNED)


def test_job_attempt_state_transition_accepts_assigned_to_running() -> None:
    ensure_valid_job_attempt_state_transition(JobAttemptState.ASSIGNED, JobAttemptState.RUNNING)


def test_job_attempt_state_transition_accepts_running_to_completed() -> None:
    ensure_valid_job_attempt_state_transition(JobAttemptState.RUNNING, JobAttemptState.COMPLETED)


def test_job_attempt_state_transition_accepts_running_to_failed() -> None:
    ensure_valid_job_attempt_state_transition(JobAttemptState.RUNNING, JobAttemptState.FAILED)


def test_job_attempt_state_transition_accepts_running_to_expired() -> None:
    ensure_valid_job_attempt_state_transition(JobAttemptState.RUNNING, JobAttemptState.EXPIRED)


def test_job_attempt_state_transition_rejects_completed_to_running() -> None:
    with pytest.raises(InvalidJobAttemptStateTransitionError):
        ensure_valid_job_attempt_state_transition(
            JobAttemptState.COMPLETED, JobAttemptState.RUNNING
        )
