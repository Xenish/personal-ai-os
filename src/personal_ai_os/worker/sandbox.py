from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, Protocol

from personal_ai_os.settings import Settings

SandboxTerminationReason = Literal[
    "completed",
    "non_zero_exit",
    "timeout",
    "cancelled",
    "docker_unavailable",
    "image_unavailable",
    "resource_limit",
    "internal_error",
]

SANDBOX_PROFILE_PYTHON_SAFE_OFFLINE_V1 = "python-safe-offline-v1"
DEFAULT_CONTAINER_USER = "65532:65532"
DEFAULT_CONTAINER_INPUT_DIR = PurePosixPath("/job/input")
DEFAULT_CONTAINER_OUTPUT_DIR = PurePosixPath("/job/output")
DEFAULT_CONTAINER_TMP_DIR = PurePosixPath("/tmp")

_DIGEST_PINNED_IMAGE_PATTERN = re.compile(r"^[^:@]+(?:/[^:@]+)*(?::[^@]+)?@sha256:[0-9a-f]{64}$")
_LOCAL_IMAGE_ID_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_DOCKER_DAEMON_UNAVAILABLE_PATTERNS = (
    "cannot connect to the docker daemon",
    "is the docker daemon running",
    "error during connect",
)
_DOCKER_IMAGE_UNAVAILABLE_PATTERNS = (
    "no such image",
    "unable to find image",
    "pull access denied",
)


@dataclass(frozen=True)
class SandboxExecutionRequest:
    execution_id: uuid.UUID
    image_reference: str
    command: tuple[str, ...]
    input_directory: Path
    output_directory: Path
    timeout_seconds: int
    memory_limit_mb: int
    cpu_limit: float
    pid_limit: int
    stdout_limit_bytes: int
    stderr_limit_bytes: int
    profile: str = SANDBOX_PROFILE_PYTHON_SAFE_OFFLINE_V1


@dataclass(frozen=True)
class OutputFileMetadata:
    logical_path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class SandboxExecutionResult:
    exit_code: int | None
    termination_reason: SandboxTerminationReason
    duration_ms: int
    stdout_preview: str
    stderr_preview: str
    stdout_truncated: bool
    stderr_truncated: bool
    timed_out: bool
    output_files: tuple[OutputFileMetadata, ...]


@dataclass(frozen=True)
class SandboxPreflightResult:
    ok: bool
    docker_cli_available: bool
    docker_daemon_available: bool
    image_policy_ok: bool
    image_available: bool
    failure_reason: SandboxTerminationReason | None
    message: str | None


class SandboxExecutor(Protocol):
    async def preflight(self) -> SandboxPreflightResult: ...

    async def execute(
        self,
        request: SandboxExecutionRequest,
        cancellation_event: asyncio.Event | None = None,
    ) -> SandboxExecutionResult: ...


class _BoundedStreamCollector:
    def __init__(self, limit_bytes: int) -> None:
        self._limit_bytes = limit_bytes
        self._buffer = bytearray()
        self.truncated = False

    def append(self, chunk: bytes) -> None:
        if not chunk:
            return
        if self._limit_bytes <= 0:
            self.truncated = True
            return
        remaining = self._limit_bytes - len(self._buffer)
        if remaining <= 0:
            self.truncated = True
            return
        if len(chunk) > remaining:
            self._buffer.extend(chunk[:remaining])
            self.truncated = True
            return
        self._buffer.extend(chunk)

    @property
    def preview(self) -> str:
        return self._buffer.decode("utf-8", errors="replace")


@dataclass(frozen=True)
class _WorkspacePaths:
    root: Path
    input_dir: Path
    output_dir: Path


@dataclass(frozen=True)
class _DockerCompletedCommand:
    exit_code: int
    stdout_preview: str
    stderr_preview: str
    stdout_truncated: bool
    stderr_truncated: bool


class DockerSandboxExecutor:
    """Isolation level 1 executor backed by Docker containers."""

    def __init__(
        self,
        *,
        workspace_root: Path,
        image_reference: str,
        timeout_seconds: int,
        memory_limit_mb: int,
        cpu_limit: float,
        pid_limit: int,
        tmpfs_size_mb: int,
        stdout_preview_limit_bytes: int,
        stderr_preview_limit_bytes: int,
        allow_mutable_image_for_tests: bool = False,
    ) -> None:
        self._workspace_root = workspace_root
        self._image_reference = image_reference
        self._timeout_seconds = timeout_seconds
        self._memory_limit_mb = memory_limit_mb
        self._cpu_limit = cpu_limit
        self._pid_limit = pid_limit
        self._tmpfs_size_mb = tmpfs_size_mb
        self._stdout_preview_limit_bytes = stdout_preview_limit_bytes
        self._stderr_preview_limit_bytes = stderr_preview_limit_bytes
        self._allow_mutable_image_for_tests = allow_mutable_image_for_tests

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        allow_mutable_image_for_tests: bool = False,
    ) -> DockerSandboxExecutor:
        return cls(
            workspace_root=Path(settings.sandbox_workspace_root),
            image_reference=str(settings.sandbox_image_reference),
            timeout_seconds=int(settings.sandbox_timeout_seconds),
            memory_limit_mb=int(settings.sandbox_memory_mb),
            cpu_limit=float(settings.sandbox_cpu_limit),
            pid_limit=int(settings.sandbox_pid_limit),
            tmpfs_size_mb=int(settings.sandbox_tmpfs_size_mb),
            stdout_preview_limit_bytes=int(settings.sandbox_stdout_preview_limit_bytes),
            stderr_preview_limit_bytes=int(settings.sandbox_stderr_preview_limit_bytes),
            allow_mutable_image_for_tests=allow_mutable_image_for_tests,
        )

    async def preflight(self) -> SandboxPreflightResult:
        policy_error = self._validate_image_reference(self._image_reference)
        if policy_error is not None:
            return SandboxPreflightResult(
                ok=False,
                docker_cli_available=False,
                docker_daemon_available=False,
                image_policy_ok=False,
                image_available=False,
                failure_reason="image_unavailable",
                message=policy_error,
            )

        cli_probe = await self._run_docker_probe(
            ["docker", "version", "--format", "{{json .Client.Version}}"]
        )
        if cli_probe.failure_reason is not None:
            return SandboxPreflightResult(
                ok=False,
                docker_cli_available=False,
                docker_daemon_available=False,
                image_policy_ok=True,
                image_available=False,
                failure_reason=cli_probe.failure_reason,
                message=cli_probe.message,
            )

        daemon_probe = await self._run_docker_probe(
            ["docker", "info", "--format", "{{json .ServerVersion}}"]
        )
        if daemon_probe.failure_reason is not None:
            return SandboxPreflightResult(
                ok=False,
                docker_cli_available=True,
                docker_daemon_available=False,
                image_policy_ok=True,
                image_available=False,
                failure_reason=daemon_probe.failure_reason,
                message=daemon_probe.message,
            )

        image_probe = await self._run_docker_probe(
            ["docker", "image", "inspect", self._image_reference]
        )
        if image_probe.failure_reason is not None:
            return SandboxPreflightResult(
                ok=False,
                docker_cli_available=True,
                docker_daemon_available=True,
                image_policy_ok=True,
                image_available=False,
                failure_reason=image_probe.failure_reason,
                message=image_probe.message,
            )

        return SandboxPreflightResult(
            ok=True,
            docker_cli_available=True,
            docker_daemon_available=True,
            image_policy_ok=True,
            image_available=True,
            failure_reason=None,
            message=None,
        )

    async def execute(
        self,
        request: SandboxExecutionRequest,
        cancellation_event: asyncio.Event | None = None,
    ) -> SandboxExecutionResult:
        started = time.monotonic()
        output_files: tuple[OutputFileMetadata, ...] = ()
        workspace: _WorkspacePaths | None = None
        container_name: str | None = None
        docker_result: _DockerCompletedCommand | None = None
        termination_reason: SandboxTerminationReason = "internal_error"
        exit_code: int | None = None
        timed_out = False

        try:
            self._validate_request(request)
            workspace = self._create_workspace(request.execution_id)
            self._prepare_input_workspace(
                source_input_dir=request.input_directory,
                workspace_input_dir=workspace.input_dir,
            )
            self._prepare_output_collection_root(request.output_directory)
            container_name = self._build_container_name(request.execution_id)
            command = self._build_run_command(
                request=request,
                workspace=workspace,
                container_name=container_name,
            )

            try:
                docker_result = await self._run_docker_command(
                    command,
                    stdout_limit_bytes=request.stdout_limit_bytes,
                    stderr_limit_bytes=request.stderr_limit_bytes,
                    timeout_seconds=request.timeout_seconds,
                    cancellation_event=cancellation_event,
                )
            except TimeoutError:
                timed_out = True
                termination_reason = "timeout"
                await self._remove_container(container_name)
            except asyncio.CancelledError:
                termination_reason = "cancelled"
                await self._remove_container(container_name)
            except FileNotFoundError:
                termination_reason = "docker_unavailable"
            else:
                exit_code = docker_result.exit_code
                termination_reason = await self._classify_execution_result(
                    container_name=container_name,
                    exit_code=docker_result.exit_code,
                    stderr_preview=docker_result.stderr_preview,
                )
                if termination_reason != "timeout":
                    output_files = self._collect_output_metadata_and_copy(
                        workspace_output_dir=workspace.output_dir,
                        destination_output_dir=request.output_directory,
                    )
            finally:
                if container_name is not None:
                    await self._remove_container(container_name)

            if docker_result is None:
                return SandboxExecutionResult(
                    exit_code=exit_code,
                    termination_reason=termination_reason,
                    duration_ms=_duration_ms_since(started),
                    stdout_preview="",
                    stderr_preview="",
                    stdout_truncated=False,
                    stderr_truncated=False,
                    timed_out=timed_out,
                    output_files=output_files,
                )

            return SandboxExecutionResult(
                exit_code=exit_code,
                termination_reason=termination_reason,
                duration_ms=_duration_ms_since(started),
                stdout_preview=docker_result.stdout_preview,
                stderr_preview=docker_result.stderr_preview,
                stdout_truncated=docker_result.stdout_truncated,
                stderr_truncated=docker_result.stderr_truncated,
                timed_out=timed_out,
                output_files=output_files,
            )
        finally:
            if workspace is not None:
                shutil.rmtree(workspace.root, ignore_errors=True)

    def _validate_request(self, request: SandboxExecutionRequest) -> None:
        if request.profile != SANDBOX_PROFILE_PYTHON_SAFE_OFFLINE_V1:
            raise ValueError(f"unsupported sandbox profile: {request.profile}")
        if not request.command:
            raise ValueError("sandbox command must not be empty")
        image_error = self._validate_image_reference(request.image_reference)
        if image_error is not None:
            raise ValueError(image_error)
        if request.image_reference != self._image_reference:
            raise ValueError("sandbox image reference must match the configured server image")
        if request.timeout_seconds <= 0:
            raise ValueError("sandbox timeout must be positive")
        if request.memory_limit_mb <= 0:
            raise ValueError("sandbox memory limit must be positive")
        if request.cpu_limit <= 0:
            raise ValueError("sandbox cpu limit must be positive")
        if request.pid_limit <= 0:
            raise ValueError("sandbox pid limit must be positive")
        if request.stdout_limit_bytes < 0 or request.stderr_limit_bytes < 0:
            raise ValueError("sandbox output preview limits must not be negative")

    def _validate_image_reference(self, image_reference: str) -> str | None:
        if self._allow_mutable_image_for_tests:
            return None
        if (
            _DIGEST_PINNED_IMAGE_PATTERN.fullmatch(image_reference) is None
            and _LOCAL_IMAGE_ID_PATTERN.fullmatch(image_reference) is None
        ):
            return "sandbox image reference must be pinned by sha256 digest or local image id"
        return None

    def _create_workspace(self, execution_id: uuid.UUID) -> _WorkspacePaths:
        workspace_name = f"exec-{execution_id.hex}-{uuid.uuid4().hex[:8]}"
        root = self._workspace_root / workspace_name
        input_dir = root / "input"
        output_dir = root / "output"
        input_dir.mkdir(parents=True, exist_ok=False)
        output_dir.mkdir(parents=True, exist_ok=False)
        return _WorkspacePaths(root=root, input_dir=input_dir, output_dir=output_dir)

    def _prepare_input_workspace(
        self,
        *,
        source_input_dir: Path,
        workspace_input_dir: Path,
    ) -> None:
        if not source_input_dir.exists():
            raise ValueError("sandbox input directory does not exist")
        if not source_input_dir.is_dir():
            raise ValueError("sandbox input directory must be a directory")
        if source_input_dir.is_symlink():
            raise ValueError("sandbox input directory must not be a symlink")

        for root, dirnames, filenames in os.walk(source_input_dir, topdown=True, followlinks=False):
            current_root = Path(root)
            relative_root = current_root.relative_to(source_input_dir)
            for dirname in list(dirnames):
                source_dir = current_root / dirname
                if source_dir.is_symlink():
                    raise ValueError("sandbox input directory contains a symlink")
                (workspace_input_dir / relative_root / dirname).mkdir(parents=True, exist_ok=True)
            for filename in filenames:
                source_file = current_root / filename
                if source_file.is_symlink():
                    raise ValueError("sandbox input directory contains a symlink")
                destination_file = workspace_input_dir / relative_root / filename
                destination_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, destination_file)

    def _prepare_output_collection_root(self, output_directory: Path) -> None:
        if output_directory.exists() and output_directory.is_symlink():
            raise ValueError("sandbox output directory must not be a symlink")
        output_directory.mkdir(parents=True, exist_ok=True)

    def _build_container_name(self, execution_id: uuid.UUID) -> str:
        suffix = uuid.uuid4().hex[:8]
        return f"personal-ai-os-sbx-{execution_id.hex[:16]}-{suffix}"

    def _build_run_command(
        self,
        *,
        request: SandboxExecutionRequest,
        workspace: _WorkspacePaths,
        container_name: str,
    ) -> list[str]:
        tmpfs_size_bytes = self._tmpfs_size_mb * 1024 * 1024
        return [
            "docker",
            "run",
            "--name",
            container_name,
            "--rm=false",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            DEFAULT_CONTAINER_USER,
            "--memory",
            f"{request.memory_limit_mb}m",
            "--cpus",
            f"{request.cpu_limit:g}",
            "--pids-limit",
            str(request.pid_limit),
            "--tmpfs",
            f"{DEFAULT_CONTAINER_TMP_DIR}:rw,noexec,nosuid,nodev,size={tmpfs_size_bytes}",
            "--mount",
            _build_mount_spec(
                source=workspace.input_dir,
                target=DEFAULT_CONTAINER_INPUT_DIR,
                read_only=True,
            ),
            "--mount",
            _build_mount_spec(
                source=workspace.output_dir,
                target=DEFAULT_CONTAINER_OUTPUT_DIR,
                read_only=False,
            ),
            request.image_reference,
            *request.command,
        ]

    async def _run_docker_command(
        self,
        command: Sequence[str],
        *,
        stdout_limit_bytes: int,
        stderr_limit_bytes: int,
        timeout_seconds: int,
        cancellation_event: asyncio.Event | None,
    ) -> _DockerCompletedCommand:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        if process.stdout is None or process.stderr is None:
            raise RuntimeError("docker subprocess pipes were not created")

        stdout_collector = _BoundedStreamCollector(stdout_limit_bytes)
        stderr_collector = _BoundedStreamCollector(stderr_limit_bytes)

        stdout_task = asyncio.create_task(_read_stream(process.stdout, stdout_collector))
        stderr_task = asyncio.create_task(_read_stream(process.stderr, stderr_collector))
        wait_task = asyncio.create_task(process.wait())
        cancel_task = (
            None if cancellation_event is None else asyncio.create_task(cancellation_event.wait())
        )
        try:
            pending: set[asyncio.Task[object]] = {wait_task}
            if cancel_task is not None:
                pending.add(cancel_task)
            done, pending = await asyncio.wait(
                pending,
                timeout=timeout_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if wait_task in done:
                await wait_task
            elif cancel_task is not None and cancel_task in done:
                process.kill()
                with contextlib.suppress(ProcessLookupError):
                    await process.wait()
                raise asyncio.CancelledError("sandbox execution cancelled")
            else:
                process.kill()
                with contextlib.suppress(ProcessLookupError):
                    await process.wait()
                raise TimeoutError
        except TimeoutError:
            raise
        finally:
            wait_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await wait_task
            if cancel_task is not None:
                cancel_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cancel_task
            await asyncio.gather(stdout_task, stderr_task)

        if process.returncode is None:
            raise RuntimeError("docker subprocess exited without a return code")
        return _DockerCompletedCommand(
            exit_code=process.returncode,
            stdout_preview=stdout_collector.preview,
            stderr_preview=stderr_collector.preview,
            stdout_truncated=stdout_collector.truncated,
            stderr_truncated=stderr_collector.truncated,
        )

    async def _classify_execution_result(
        self,
        *,
        container_name: str,
        exit_code: int,
        stderr_preview: str,
    ) -> SandboxTerminationReason:
        if exit_code == 0:
            return "completed"
        if _contains_any(stderr_preview, _DOCKER_DAEMON_UNAVAILABLE_PATTERNS):
            return "docker_unavailable"
        if _contains_any(stderr_preview, _DOCKER_IMAGE_UNAVAILABLE_PATTERNS):
            return "image_unavailable"
        state = await self._inspect_container_state(container_name)
        if state is not None and bool(state.get("OOMKilled")):
            return "resource_limit"
        return "non_zero_exit"

    async def _inspect_container_state(self, container_name: str) -> dict[str, object] | None:
        try:
            probe = await self._run_docker_probe(
                [
                    "docker",
                    "inspect",
                    "--format",
                    "{{json .State}}",
                    container_name,
                ]
            )
        except Exception:
            return None
        if probe.failure_reason is not None or probe.message is None:
            return None
        try:
            parsed = json.loads(probe.message)
        except json.JSONDecodeError:
            return None
        if not isinstance(parsed, dict):
            return None
        return parsed

    async def _remove_container(self, container_name: str) -> None:
        with contextlib.suppress(Exception):
            await self._run_docker_probe(["docker", "rm", "-f", container_name])

    async def _run_docker_probe(self, command: Sequence[str]) -> SandboxPreflightResult:
        try:
            completed = await self._run_docker_command(
                command,
                stdout_limit_bytes=16 * 1024,
                stderr_limit_bytes=16 * 1024,
                timeout_seconds=max(self._timeout_seconds, 5),
                cancellation_event=None,
            )
        except FileNotFoundError:
            return SandboxPreflightResult(
                ok=False,
                docker_cli_available=False,
                docker_daemon_available=False,
                image_policy_ok=False,
                image_available=False,
                failure_reason="docker_unavailable",
                message="docker CLI executable is not available",
            )
        except TimeoutError:
            return SandboxPreflightResult(
                ok=False,
                docker_cli_available=True,
                docker_daemon_available=False,
                image_policy_ok=False,
                image_available=False,
                failure_reason="docker_unavailable",
                message="docker command timed out during preflight",
            )

        if completed.exit_code == 0:
            message = completed.stdout_preview.strip() or completed.stderr_preview.strip() or None
            return SandboxPreflightResult(
                ok=True,
                docker_cli_available=True,
                docker_daemon_available=True,
                image_policy_ok=True,
                image_available=True,
                failure_reason=None,
                message=message,
            )

        stderr = completed.stderr_preview.lower()
        stdout = completed.stdout_preview.lower()
        combined = "\n".join(part for part in (stdout, stderr) if part)
        if _contains_any(combined, _DOCKER_DAEMON_UNAVAILABLE_PATTERNS):
            failure_reason: SandboxTerminationReason = "docker_unavailable"
        elif _contains_any(combined, _DOCKER_IMAGE_UNAVAILABLE_PATTERNS):
            failure_reason = "image_unavailable"
        else:
            failure_reason = "internal_error"
        message = completed.stderr_preview.strip() or completed.stdout_preview.strip() or None
        return SandboxPreflightResult(
            ok=False,
            docker_cli_available=True,
            docker_daemon_available=failure_reason != "docker_unavailable",
            image_policy_ok=failure_reason != "image_unavailable",
            image_available=False,
            failure_reason=failure_reason,
            message=message,
        )

    def _collect_output_metadata_and_copy(
        self,
        *,
        workspace_output_dir: Path,
        destination_output_dir: Path,
    ) -> tuple[OutputFileMetadata, ...]:
        destination_root = destination_output_dir.resolve()
        collected: list[OutputFileMetadata] = []

        for root, dirnames, filenames in os.walk(
            workspace_output_dir,
            topdown=True,
            followlinks=False,
        ):
            current_root = Path(root)
            relative_root = current_root.relative_to(workspace_output_dir)
            for dirname in list(dirnames):
                source_dir = current_root / dirname
                if source_dir.is_symlink():
                    raise ValueError("sandbox output directory contains a symlink")
                destination_dir = destination_root / relative_root / dirname
                destination_dir.mkdir(parents=True, exist_ok=True)
                _ensure_within_root(destination_root, destination_dir.resolve())
            for filename in filenames:
                source_file = current_root / filename
                if source_file.is_symlink():
                    raise ValueError("sandbox output directory contains a symlink")
                if not source_file.is_file():
                    raise ValueError("sandbox output entries must be regular files")
                relative_path = (relative_root / filename).as_posix()
                normalized_relative_path = _normalize_relative_path(relative_path)
                destination_file = destination_root / normalized_relative_path
                destination_file.parent.mkdir(parents=True, exist_ok=True)
                resolved_parent = destination_file.parent.resolve()
                _ensure_within_root(destination_root, resolved_parent)
                shutil.copy2(source_file, destination_file)
                collected.append(
                    OutputFileMetadata(
                        logical_path=normalized_relative_path,
                        size_bytes=destination_file.stat().st_size,
                        sha256=_sha256_file(destination_file),
                    )
                )
        collected.sort(key=lambda item: item.logical_path)
        return tuple(collected)


def _build_mount_spec(*, source: Path, target: PurePosixPath, read_only: bool) -> str:
    spec = f"type=bind,src={source.resolve()},dst={target.as_posix()}"
    if read_only:
        return f"{spec},readonly"
    return spec


async def _read_stream(
    stream: asyncio.StreamReader,
    collector: _BoundedStreamCollector,
) -> None:
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            return
        collector.append(chunk)


def _duration_ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _contains_any(candidate: str, patterns: Iterable[str]) -> bool:
    lowered = candidate.lower()
    return any(pattern in lowered for pattern in patterns)


def _normalize_relative_path(path: str) -> str:
    pure = PurePosixPath(path)
    if pure.is_absolute():
        raise ValueError("absolute output paths are not allowed")
    if any(part in {"", ".", ".."} for part in pure.parts):
        raise ValueError("path traversal is not allowed for output files")
    normalized = pure.as_posix()
    if normalized == "":
        raise ValueError("output path must not be empty")
    return normalized


def _ensure_within_root(root: Path, candidate: Path) -> None:
    if root != candidate and root not in candidate.parents:
        raise ValueError("path escapes configured output root")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(8192)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()
