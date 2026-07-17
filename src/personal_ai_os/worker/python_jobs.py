from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
import uuid
from pathlib import Path

from personal_ai_os.application.python_jobs import (
    PYTHON_SCRIPT_CONTAINER_PATH,
    PYTHON_SCRIPT_EXECUTION_PROFILE,
    PYTHON_SCRIPT_INTERPRETER_PATH,
    PYTHON_SCRIPT_REQUIRED_CAPABILITIES,
    PYTHON_SCRIPT_SCHEMA_VERSION,
    PythonScriptExecutionResult,
    PythonScriptJobPayload,
)
from personal_ai_os.settings import Settings
from personal_ai_os.worker.client import ClaimedJob, CoreApiClient, RemoteArtifact
from personal_ai_os.worker.errors import JobExecutionError, LeaseLostError
from personal_ai_os.worker.sandbox import (
    DockerSandboxExecutor,
    SandboxExecutionRequest,
    SandboxExecutionResult,
)

logger = logging.getLogger(__name__)


class PythonScriptJobHandler:
    def __init__(
        self,
        *,
        settings: Settings,
        api_client: CoreApiClient,
        sandbox_executor: DockerSandboxExecutor,
    ) -> None:
        self._settings = settings
        self._api_client = api_client
        self._sandbox_executor = sandbox_executor
        self._available = False
        self._last_prepare_status = "not_prepared"

    @property
    def last_prepare_status(self) -> str:
        return self._last_prepare_status

    @property
    def effective_capabilities(self) -> list[str]:
        if not self._available:
            return []
        return list(PYTHON_SCRIPT_REQUIRED_CAPABILITIES)

    async def prepare(self) -> bool:
        if self._available:
            return True
        preflight = await self._sandbox_executor.preflight()
        self._available = preflight.ok
        self._last_prepare_status = (
            "ready" if preflight.ok else (preflight.failure_reason or "preflight_failed")
        )
        if not preflight.ok:
            logger.warning(
                "python_script handler preflight unavailable",
                extra={"prepare_status": self._last_prepare_status},
            )
        return self._available

    async def execute(
        self,
        claimed_job: ClaimedJob,
        worker_id: str,
        cancellation_event: asyncio.Event,
    ) -> dict[str, object]:
        del worker_id
        payload = _validate_payload(claimed_job.payload)
        if cancellation_event.is_set():
            return _build_execution_result(
                execution_result=SandboxExecutionResult(
                    exit_code=None,
                    termination_reason="cancelled",
                    duration_ms=0,
                    stdout_preview="",
                    stderr_preview="",
                    stdout_truncated=False,
                    stderr_truncated=False,
                    timed_out=False,
                    output_files=(),
                ),
                artifact_ids=[],
            )

        with tempfile.TemporaryDirectory(prefix="python-script-job-") as temp_dir:
            temp_root = Path(temp_dir)
            downloaded_script_path = temp_root / "download" / "script.py"
            sandbox_input_root = temp_root / "sandbox-input"
            sandbox_output_root = temp_root / "sandbox-output"
            sandbox_input_root.mkdir(parents=True, exist_ok=True)
            sandbox_output_root.mkdir(parents=True, exist_ok=True)

            artifact_metadata = await self._get_script_artifact_metadata(
                attempt_id=claimed_job.attempt_id,
                lease_token=claimed_job.lease_token,
                script_artifact_id=payload.script_artifact_id,
            )
            if cancellation_event.is_set():
                return _cancelled_result()

            await self._api_client.download_input_artifact(
                attempt_id=claimed_job.attempt_id,
                artifact_id=payload.script_artifact_id,
                lease_token=claimed_job.lease_token,
                destination_path=downloaded_script_path,
            )
            _verify_downloaded_artifact(
                file_path=downloaded_script_path,
                expected_sha256=artifact_metadata.sha256,
                expected_size_bytes=artifact_metadata.size_bytes,
            )
            normalized_script_path = sandbox_input_root / "main.py"
            normalized_script_path.write_bytes(downloaded_script_path.read_bytes())

            execution_result = await self._sandbox_executor.execute(
                SandboxExecutionRequest(
                    execution_id=uuid.uuid4(),
                    image_reference=self._settings.sandbox_image_reference,
                    command=(
                        PYTHON_SCRIPT_INTERPRETER_PATH,
                        PYTHON_SCRIPT_CONTAINER_PATH,
                        *payload.arguments,
                    ),
                    input_directory=sandbox_input_root,
                    output_directory=sandbox_output_root,
                    timeout_seconds=self._settings.sandbox_timeout_seconds,
                    memory_limit_mb=self._settings.sandbox_memory_mb,
                    cpu_limit=self._settings.sandbox_cpu_limit,
                    pid_limit=self._settings.sandbox_pid_limit,
                    stdout_limit_bytes=self._settings.sandbox_stdout_preview_limit_bytes,
                    stderr_limit_bytes=self._settings.sandbox_stderr_preview_limit_bytes,
                    profile=PYTHON_SCRIPT_EXECUTION_PROFILE,
                ),
                cancellation_event=cancellation_event,
            )

            if cancellation_event.is_set() or execution_result.termination_reason == "cancelled":
                return _build_execution_result(execution_result=execution_result, artifact_ids=[])

            if (
                execution_result.termination_reason == "completed"
                and execution_result.exit_code == 0
            ):
                try:
                    artifact_ids = await self._upload_output_artifacts(
                        attempt_id=claimed_job.attempt_id,
                        lease_token=claimed_job.lease_token,
                        output_root=sandbox_output_root,
                        execution_result=execution_result,
                        cancellation_event=cancellation_event,
                    )
                except JobExecutionError as exc:
                    if exc.result is None:
                        exc.result = _build_execution_result(
                            execution_result=execution_result,
                            artifact_ids=[],
                        )
                    raise
                return _build_execution_result(
                    execution_result=execution_result,
                    artifact_ids=artifact_ids,
                )

            failure_result = _build_execution_result(
                execution_result=execution_result,
                artifact_ids=[],
            )
            error_code, retryable = _classify_failure(execution_result)
            raise JobExecutionError(
                error_code=error_code,
                error_message=_failure_message(execution_result),
                retryable=retryable,
                result=failure_result,
            )

    async def _get_script_artifact_metadata(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        script_artifact_id: uuid.UUID,
    ) -> RemoteArtifact:
        artifacts = await self._api_client.list_input_artifacts(
            attempt_id=attempt_id,
            lease_token=lease_token,
        )
        for artifact in artifacts:
            if artifact.artifact_id == script_artifact_id:
                return artifact
        raise JobExecutionError(
            error_code="SCRIPT_ARTIFACT_NOT_FOUND",
            error_message="python script artifact is not attached to the claimed job",
            retryable=False,
        )

    async def _upload_output_artifacts(
        self,
        *,
        attempt_id: uuid.UUID,
        lease_token: str,
        output_root: Path,
        execution_result: SandboxExecutionResult,
        cancellation_event: asyncio.Event,
    ) -> list[uuid.UUID]:
        _enforce_output_limits(settings=self._settings, execution_result=execution_result)
        artifact_ids: list[uuid.UUID] = []
        for output_file in execution_result.output_files:
            if cancellation_event.is_set():
                raise LeaseLostError("python script execution cancelled before output upload")
            artifact = await self._api_client.upload_output_artifact(
                attempt_id=attempt_id,
                lease_token=lease_token,
                logical_path=output_file.logical_path,
                file_path=output_root / output_file.logical_path,
                idempotency_key=_build_output_idempotency_key(
                    attempt_id=attempt_id,
                    logical_path=output_file.logical_path,
                    sha256=output_file.sha256,
                ),
            )
            artifact_ids.append(artifact.artifact_id)
        return artifact_ids


def _validate_payload(payload: dict[str, object]) -> PythonScriptJobPayload:
    try:
        return PythonScriptJobPayload.model_validate(payload)
    except Exception as exc:
        raise JobExecutionError(
            error_code="INVALID_PYTHON_SCRIPT_PAYLOAD",
            error_message="python script job payload is invalid",
            retryable=False,
        ) from exc


def _verify_downloaded_artifact(
    *,
    file_path: Path,
    expected_sha256: str,
    expected_size_bytes: int,
) -> None:
    body = file_path.read_bytes()
    if len(body) != expected_size_bytes:
        raise JobExecutionError(
            error_code="SCRIPT_ARTIFACT_SIZE_MISMATCH",
            error_message="downloaded python script artifact size did not match metadata",
            retryable=False,
        )
    if hashlib.sha256(body).hexdigest() != expected_sha256:
        raise JobExecutionError(
            error_code="SCRIPT_ARTIFACT_SHA256_MISMATCH",
            error_message="downloaded python script artifact checksum did not match metadata",
            retryable=False,
        )


def _build_execution_result(
    *,
    execution_result: SandboxExecutionResult,
    artifact_ids: list[uuid.UUID],
) -> dict[str, object]:
    result = PythonScriptExecutionResult(
        schema_version=PYTHON_SCRIPT_SCHEMA_VERSION,
        execution_profile=PYTHON_SCRIPT_EXECUTION_PROFILE,
        exit_code=execution_result.exit_code,
        termination_reason=execution_result.termination_reason,
        duration_ms=execution_result.duration_ms,
        stdout_preview=execution_result.stdout_preview,
        stderr_preview=execution_result.stderr_preview,
        stdout_truncated=execution_result.stdout_truncated,
        stderr_truncated=execution_result.stderr_truncated,
        artifact_ids=artifact_ids,
    )
    return result.model_dump(mode="json")


def _classify_failure(execution_result: SandboxExecutionResult) -> tuple[str, bool]:
    if execution_result.termination_reason == "docker_unavailable":
        return "SANDBOX_DOCKER_UNAVAILABLE", True
    if execution_result.termination_reason == "image_unavailable":
        return "SANDBOX_IMAGE_UNAVAILABLE", True
    if execution_result.termination_reason == "internal_error":
        return "SANDBOX_INTERNAL_ERROR", True
    if execution_result.termination_reason == "timeout":
        return "PYTHON_SCRIPT_TIMEOUT", False
    if execution_result.termination_reason == "resource_limit":
        return "PYTHON_SCRIPT_RESOURCE_LIMIT", False
    if execution_result.termination_reason == "non_zero_exit":
        return "PYTHON_SCRIPT_NON_ZERO_EXIT", False
    return "PYTHON_SCRIPT_EXECUTION_CANCELLED", False


def _failure_message(execution_result: SandboxExecutionResult) -> str:
    if execution_result.termination_reason == "timeout":
        return "python script exceeded sandbox timeout"
    if execution_result.termination_reason == "resource_limit":
        return "python script exceeded sandbox resource limits"
    if execution_result.termination_reason == "docker_unavailable":
        return "sandbox Docker runtime is unavailable"
    if execution_result.termination_reason == "image_unavailable":
        return "sandbox image is unavailable"
    if execution_result.termination_reason == "internal_error":
        return "sandbox execution failed before the workload started"
    return "python script exited with a non-zero status"


def _enforce_output_limits(
    *,
    settings: Settings,
    execution_result: SandboxExecutionResult,
) -> None:
    if len(execution_result.output_files) > settings.artifact_max_output_artifact_count:
        raise JobExecutionError(
            error_code="OUTPUT_ARTIFACT_COUNT_LIMIT_EXCEEDED",
            error_message="python script produced too many output files",
            retryable=False,
        )
    total_size = 0
    for output_file in execution_result.output_files:
        if output_file.size_bytes > settings.artifact_max_output_file_size_bytes:
            raise JobExecutionError(
                error_code="OUTPUT_ARTIFACT_FILE_SIZE_LIMIT_EXCEEDED",
                error_message="python script produced an oversized output file",
                retryable=False,
            )
        total_size += output_file.size_bytes
    if total_size > settings.artifact_max_output_total_size_bytes:
        raise JobExecutionError(
            error_code="OUTPUT_ARTIFACT_TOTAL_SIZE_LIMIT_EXCEEDED",
            error_message="python script produced too much output data",
            retryable=False,
        )


def _build_output_idempotency_key(
    *,
    attempt_id: uuid.UUID,
    logical_path: str,
    sha256: str,
) -> str:
    return hashlib.sha256(f"{attempt_id}:{logical_path}:{sha256}".encode()).hexdigest()


def _cancelled_result() -> dict[str, object]:
    return _build_execution_result(
        execution_result=SandboxExecutionResult(
            exit_code=None,
            termination_reason="cancelled",
            duration_ms=0,
            stdout_preview="",
            stderr_preview="",
            stdout_truncated=False,
            stderr_truncated=False,
            timed_out=False,
            output_files=(),
        ),
        artifact_ids=[],
    )
