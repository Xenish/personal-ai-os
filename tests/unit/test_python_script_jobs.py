from __future__ import annotations

import uuid

import pytest

from personal_ai_os.application.errors import InvalidRequestError
from personal_ai_os.application.python_jobs import PYTHON_SCRIPT_EXECUTION_PROFILE
from personal_ai_os.application.services.jobs import _validate_python_script_arguments
from personal_ai_os.settings import Settings
from personal_ai_os.worker.errors import JobExecutionError
from personal_ai_os.worker.python_jobs import (
    _build_execution_result,
    _classify_failure,
    _enforce_output_limits,
)
from personal_ai_os.worker.sandbox import OutputFileMetadata, SandboxExecutionResult


def test_python_script_arguments_reject_unsupported_schema_controls() -> None:
    with pytest.raises(InvalidRequestError, match="Docker flags"):
        _validate_python_script_arguments(
            arguments=["--network"],
            max_argument_count=8,
            max_argument_length=32,
        )


def test_python_script_arguments_reject_nul_bytes() -> None:
    with pytest.raises(InvalidRequestError, match="NUL"):
        _validate_python_script_arguments(
            arguments=["hello\x00world"],
            max_argument_count=8,
            max_argument_length=32,
        )


def test_python_script_arguments_reject_count_limit() -> None:
    with pytest.raises(InvalidRequestError, match="count limit"):
        _validate_python_script_arguments(
            arguments=["a", "b", "c"],
            max_argument_count=2,
            max_argument_length=32,
        )


def test_python_script_arguments_reject_length_limit() -> None:
    with pytest.raises(InvalidRequestError, match="length limit"):
        _validate_python_script_arguments(
            arguments=["x" * 33],
            max_argument_count=8,
            max_argument_length=32,
        )


def test_python_script_failure_classification_distinguishes_retryable_infra() -> None:
    retryable_code, retryable = _classify_failure(
        SandboxExecutionResult(
            exit_code=None,
            termination_reason="docker_unavailable",
            duration_ms=1,
            stdout_preview="",
            stderr_preview="",
            stdout_truncated=False,
            stderr_truncated=False,
            timed_out=False,
            output_files=(),
        )
    )
    deterministic_code, deterministic = _classify_failure(
        SandboxExecutionResult(
            exit_code=7,
            termination_reason="non_zero_exit",
            duration_ms=1,
            stdout_preview="",
            stderr_preview="",
            stdout_truncated=False,
            stderr_truncated=False,
            timed_out=False,
            output_files=(),
        )
    )

    assert (retryable_code, retryable) == ("SANDBOX_DOCKER_UNAVAILABLE", True)
    assert (deterministic_code, deterministic) == ("PYTHON_SCRIPT_NON_ZERO_EXIT", False)


def test_output_limit_enforcement_rejects_excess_files(settings: Settings) -> None:
    with pytest.raises(JobExecutionError, match="too many output files"):
        _enforce_output_limits(
            settings=settings.model_copy(update={"artifact_max_output_artifact_count": 1}),
            execution_result=SandboxExecutionResult(
                exit_code=0,
                termination_reason="completed",
                duration_ms=1,
                stdout_preview="",
                stderr_preview="",
                stdout_truncated=False,
                stderr_truncated=False,
                timed_out=False,
                output_files=(
                    OutputFileMetadata("a.txt", 1, "a" * 64),
                    OutputFileMetadata("b.txt", 1, "b" * 64),
                ),
            ),
        )


def test_structured_result_serialization_omits_paths() -> None:
    payload = _build_execution_result(
        execution_result=SandboxExecutionResult(
            exit_code=0,
            termination_reason="completed",
            duration_ms=10,
            stdout_preview="ok",
            stderr_preview="",
            stdout_truncated=False,
            stderr_truncated=False,
            timed_out=False,
            output_files=(OutputFileMetadata("result.txt", 4, "c" * 64),),
        ),
        artifact_ids=[uuid.uuid4()],
    )

    assert payload["execution_profile"] == PYTHON_SCRIPT_EXECUTION_PROFILE
    assert "output_files" not in payload
    assert "workspace" not in payload
