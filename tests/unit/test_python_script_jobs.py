from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from personal_ai_os.application.errors import InvalidRequestError
from personal_ai_os.application.python_jobs import (
    PYTHON_SCRIPT_CONTAINER_PATH,
    PYTHON_SCRIPT_EXECUTION_PROFILE,
    PYTHON_SCRIPT_INTERPRETER_PATH,
)
from personal_ai_os.application.services.jobs import _validate_python_script_arguments
from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import ClaimedJob, RemoteArtifact
from personal_ai_os.worker.errors import JobExecutionError
from personal_ai_os.worker.python_jobs import (
    PythonScriptJobHandler,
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


@dataclass
class _CapturingSandboxExecutor:
    captured_request: Any | None = None
    captured_script_body: bytes | None = None
    captured_script_mode: int | None = None

    async def preflight(self) -> Any:
        return type("Preflight", (), {"ok": True})()

    async def execute(
        self,
        request: Any,
        cancellation_event: asyncio.Event | None = None,
    ) -> SandboxExecutionResult:
        del cancellation_event
        self.captured_request = request
        script_path = request.input_directory / "main.py"
        assert script_path.exists()
        self.captured_script_body = script_path.read_bytes()
        self.captured_script_mode = script_path.stat().st_mode
        return SandboxExecutionResult(
            exit_code=0,
            termination_reason="completed",
            duration_ms=1,
            stdout_preview="ok",
            stderr_preview="",
            stdout_truncated=False,
            stderr_truncated=False,
            timed_out=False,
            output_files=(),
        )


@dataclass
class _FlakyPreflightSandboxExecutor:
    results: list[bool]
    calls: int = 0

    async def preflight(self) -> Any:
        index = min(self.calls, len(self.results) - 1)
        ok = self.results[index]
        self.calls += 1
        return type(
            "Preflight",
            (),
            {
                "ok": ok,
                "failure_reason": None if ok else "docker_unavailable",
            },
        )()

    async def execute(self, request: Any, cancellation_event: asyncio.Event | None = None) -> Any:
        del request, cancellation_event
        raise AssertionError("execute should not be called in prepare tests")


@dataclass
class _FakeApiClient:
    script_body: bytes
    listed_artifacts: list[RemoteArtifact]
    downloaded_to: Path | None = None

    async def list_input_artifacts(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
    ) -> list[RemoteArtifact]:
        del attempt_id, lease_token
        return self.listed_artifacts

    async def download_input_artifact(
        self,
        *,
        attempt_id: uuid.UUID,
        artifact_id: uuid.UUID,
        lease_token: str,
        destination_path: Path,
    ) -> None:
        del attempt_id, artifact_id, lease_token
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        destination_path.write_bytes(self.script_body)
        self.downloaded_to = destination_path

    async def upload_output_artifact(self, **kwargs: Any) -> Any:
        raise AssertionError(f"unexpected output upload: {kwargs}")


async def test_python_script_handler_executes_script_via_explicit_interpreter(
    settings: Settings,
) -> None:
    script_body = b"print('hello')\n"
    script_artifact_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    api_client = _FakeApiClient(
        script_body=script_body,
        listed_artifacts=[
            RemoteArtifact(
                artifact_id=script_artifact_id,
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                role="input",
                logical_path="script.py",
                content_type="text/x-python",
                size_bytes=len(script_body),
                sha256=hashlib.sha256(script_body).hexdigest(),
                created_at=datetime.now(UTC),
            )
        ],
    )
    sandbox_executor = _CapturingSandboxExecutor()
    handler = PythonScriptJobHandler(
        settings=settings,
        api_client=cast(Any, api_client),
        sandbox_executor=cast(Any, sandbox_executor),
    )

    await handler.execute(
        ClaimedJob(
            job_id=uuid.uuid4(),
            attempt_id=attempt_id,
            job_type="python_script",
            payload={
                "schema_version": 1,
                "script_artifact_id": str(script_artifact_id),
                "arguments": ["--alpha", "beta", "--gamma=delta"],
            },
            lease_token="lease-token",
            lease_expires_at=datetime.now(UTC),
            attempt_number=1,
        ),
        "worker-123",
        asyncio.Event(),
    )

    assert sandbox_executor.captured_request is not None
    command = sandbox_executor.captured_request.command
    assert command[0] == PYTHON_SCRIPT_INTERPRETER_PATH
    assert command[1] == PYTHON_SCRIPT_CONTAINER_PATH
    assert command.count(PYTHON_SCRIPT_INTERPRETER_PATH) == 1
    assert command.count(PYTHON_SCRIPT_CONTAINER_PATH) == 1
    assert command == (
        PYTHON_SCRIPT_INTERPRETER_PATH,
        PYTHON_SCRIPT_CONTAINER_PATH,
        "--alpha",
        "beta",
        "--gamma=delta",
    )


async def test_python_script_handler_keeps_normalized_host_script_non_executable(
    settings: Settings,
) -> None:
    script_body = b"print('hello')\n"
    script_artifact_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    api_client = _FakeApiClient(
        script_body=script_body,
        listed_artifacts=[
            RemoteArtifact(
                artifact_id=script_artifact_id,
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                role="input",
                logical_path="script.py",
                content_type="text/x-python",
                size_bytes=len(script_body),
                sha256=hashlib.sha256(script_body).hexdigest(),
                created_at=datetime.now(UTC),
            )
        ],
    )
    sandbox_executor = _CapturingSandboxExecutor()
    handler = PythonScriptJobHandler(
        settings=settings,
        api_client=cast(Any, api_client),
        sandbox_executor=cast(Any, sandbox_executor),
    )

    await handler.execute(
        ClaimedJob(
            job_id=uuid.uuid4(),
            attempt_id=attempt_id,
            job_type="python_script",
            payload={
                "schema_version": 1,
                "script_artifact_id": str(script_artifact_id),
                "arguments": [],
            },
            lease_token="lease-token",
            lease_expires_at=datetime.now(UTC),
            attempt_number=1,
        ),
        "worker-123",
        asyncio.Event(),
    )

    assert sandbox_executor.captured_request is not None
    assert sandbox_executor.captured_script_mode is not None
    assert sandbox_executor.captured_script_mode & 0o111 == 0


async def test_python_script_handler_retries_prepare_until_available(settings: Settings) -> None:
    handler = PythonScriptJobHandler(
        settings=settings,
        api_client=cast(Any, _FakeApiClient(script_body=b"", listed_artifacts=[])),
        sandbox_executor=cast(Any, _FlakyPreflightSandboxExecutor(results=[False, True])),
    )

    first = await handler.prepare()
    second = await handler.prepare()

    assert first is False
    assert second is True
    assert handler.last_prepare_status == "ready"
    assert handler.effective_capabilities == ["docker", "python_script_v1"]


async def test_python_script_handler_mounts_script_at_same_path_passed_to_container(
    settings: Settings,
) -> None:
    script_body = b"print('path-check')\n"
    script_artifact_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    api_client = _FakeApiClient(
        script_body=script_body,
        listed_artifacts=[
            RemoteArtifact(
                artifact_id=script_artifact_id,
                job_id=uuid.uuid4(),
                attempt_id=attempt_id,
                role="input",
                logical_path="script.py",
                content_type="text/x-python",
                size_bytes=len(script_body),
                sha256=hashlib.sha256(script_body).hexdigest(),
                created_at=datetime.now(UTC),
            )
        ],
    )
    sandbox_executor = _CapturingSandboxExecutor()
    handler = PythonScriptJobHandler(
        settings=settings,
        api_client=cast(Any, api_client),
        sandbox_executor=cast(Any, sandbox_executor),
    )

    await handler.execute(
        ClaimedJob(
            job_id=uuid.uuid4(),
            attempt_id=attempt_id,
            job_type="python_script",
            payload={
                "schema_version": 1,
                "script_artifact_id": str(script_artifact_id),
                "arguments": [],
            },
            lease_token="lease-token",
            lease_expires_at=datetime.now(UTC),
            attempt_number=1,
        ),
        "worker-123",
        asyncio.Event(),
    )

    assert sandbox_executor.captured_request is not None
    assert sandbox_executor.captured_request.input_directory.name == "sandbox-input"
    assert api_client.downloaded_to is not None
    assert api_client.downloaded_to.name == "script.py"
    assert Path(PYTHON_SCRIPT_CONTAINER_PATH).name == "main.py"
    assert sandbox_executor.captured_script_body == script_body
