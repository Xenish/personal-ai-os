from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import pytest

from personal_ai_os.worker.sandbox import (
    DEFAULT_CONTAINER_INPUT_DIR,
    DEFAULT_CONTAINER_OUTPUT_DIR,
    DockerSandboxExecutor,
    SandboxExecutionRequest,
)


class _FakeProcess:
    def __init__(self, *, stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0) -> None:
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self.stdout.feed_data(stdout)
        self.stdout.feed_eof()
        self.stderr.feed_data(stderr)
        self.stderr.feed_eof()
        self.returncode = returncode
        self.killed = False

    async def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:
        self.killed = True


def _build_executor(tmp_path: Path) -> DockerSandboxExecutor:
    return DockerSandboxExecutor(
        workspace_root=tmp_path / "workspaces",
        image_reference=(
            "registry.example.com/personal-ai-os/python-safe-offline"
            "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        ),
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.5,
        pid_limit=64,
        tmpfs_size_mb=32,
        stdout_preview_limit_bytes=8,
        stderr_preview_limit_bytes=8,
    )


def _build_request(tmp_path: Path, executor: DockerSandboxExecutor) -> SandboxExecutionRequest:
    input_dir = tmp_path / "input"
    output_dir = tmp_path / "collected-output"
    input_dir.mkdir(parents=True)
    (input_dir / "payload.txt").write_text("hello", encoding="utf-8")
    return SandboxExecutionRequest(
        execution_id=uuid.uuid4(),
        image_reference=executor._image_reference,
        command=("python", "-c", "print('ok')"),
        input_directory=input_dir,
        output_directory=output_dir,
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.5,
        pid_limit=64,
        stdout_limit_bytes=8,
        stderr_limit_bytes=8,
    )


def test_docker_command_construction_includes_expected_prefix(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    request = _build_request(tmp_path, executor)
    workspace = executor._create_workspace(request.execution_id)
    command = executor._build_run_command(
        request=request,
        workspace=workspace,
        container_name="sandbox-test",
    )

    assert command[:4] == ["docker", "run", "--name", "sandbox-test"]


def test_docker_command_includes_required_isolation_flags(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    request = _build_request(tmp_path, executor)
    workspace = executor._create_workspace(request.execution_id)
    command = executor._build_run_command(
        request=request,
        workspace=workspace,
        container_name="sandbox-test",
    )

    assert "--network" in command and command[command.index("--network") + 1] == "none"
    assert "--read-only" in command
    assert "--cap-drop" in command and command[command.index("--cap-drop") + 1] == "ALL"
    assert "--security-opt" in command
    assert command[command.index("--security-opt") + 1] == "no-new-privileges"


def test_docker_command_includes_resource_limits(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    request = _build_request(tmp_path, executor)
    workspace = executor._create_workspace(request.execution_id)
    command = executor._build_run_command(
        request=request,
        workspace=workspace,
        container_name="sandbox-test",
    )

    assert "--memory" in command and command[command.index("--memory") + 1] == "256m"
    assert "--cpus" in command and command[command.index("--cpus") + 1] == "1.5"
    assert "--pids-limit" in command and command[command.index("--pids-limit") + 1] == "64"


def test_docker_command_mounts_only_input_and_output_directories(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    request = _build_request(tmp_path, executor)
    workspace = executor._create_workspace(request.execution_id)
    command = executor._build_run_command(
        request=request,
        workspace=workspace,
        container_name="sandbox-test",
    )

    mount_indices = [index for index, part in enumerate(command) if part == "--mount"]
    mounts = [command[index + 1] for index in mount_indices]
    assert len(mounts) == 2
    assert any(f"dst={DEFAULT_CONTAINER_INPUT_DIR.as_posix()}" in mount for mount in mounts)
    assert any(f"dst={DEFAULT_CONTAINER_OUTPUT_DIR.as_posix()}" in mount for mount in mounts)
    assert all("/var/run/docker.sock" not in mount for mount in mounts)


def test_input_mount_is_read_only(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    request = _build_request(tmp_path, executor)
    workspace = executor._create_workspace(request.execution_id)
    command = executor._build_run_command(
        request=request,
        workspace=workspace,
        container_name="sandbox-test",
    )

    mounts = [command[index + 1] for index, part in enumerate(command) if part == "--mount"]
    input_mount = next(
        mount for mount in mounts if f"dst={DEFAULT_CONTAINER_INPUT_DIR.as_posix()}" in mount
    )
    assert input_mount.endswith(",readonly")


def test_mutable_image_references_are_rejected(tmp_path: Path) -> None:
    executor = DockerSandboxExecutor(
        workspace_root=tmp_path / "workspaces",
        image_reference="python:latest",
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.0,
        pid_limit=64,
        tmpfs_size_mb=32,
        stdout_preview_limit_bytes=8,
        stderr_preview_limit_bytes=8,
    )
    request = SandboxExecutionRequest(
        execution_id=uuid.uuid4(),
        image_reference="python:latest",
        command=("python", "-c", "print('x')"),
        input_directory=tmp_path,
        output_directory=tmp_path / "out",
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.0,
        pid_limit=64,
        stdout_limit_bytes=8,
        stderr_limit_bytes=8,
    )

    with pytest.raises(ValueError, match="pinned by sha256 digest"):
        executor._validate_request(request)


def test_placeholder_digest_image_references_are_rejected(tmp_path: Path) -> None:
    executor = DockerSandboxExecutor(
        workspace_root=tmp_path / "workspaces",
        image_reference=(
            "registry.example.com/personal-ai-os/python-safe-offline"
            "@sha256:replace-with-real-digest"
        ),
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.0,
        pid_limit=64,
        tmpfs_size_mb=32,
        stdout_preview_limit_bytes=8,
        stderr_preview_limit_bytes=8,
    )
    request = SandboxExecutionRequest(
        execution_id=uuid.uuid4(),
        image_reference=(
            "registry.example.com/personal-ai-os/python-safe-offline"
            "@sha256:replace-with-real-digest"
        ),
        command=("python", "-c", "print('x')"),
        input_directory=tmp_path,
        output_directory=tmp_path / "out",
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.0,
        pid_limit=64,
        stdout_limit_bytes=8,
        stderr_limit_bytes=8,
    )

    with pytest.raises(ValueError, match="pinned by sha256 digest"):
        executor._validate_request(request)


def test_local_image_id_references_are_accepted(tmp_path: Path) -> None:
    executor = DockerSandboxExecutor(
        workspace_root=tmp_path / "workspaces",
        image_reference=("sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"),
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.0,
        pid_limit=64,
        tmpfs_size_mb=32,
        stdout_preview_limit_bytes=8,
        stderr_preview_limit_bytes=8,
    )
    request = SandboxExecutionRequest(
        execution_id=uuid.uuid4(),
        image_reference=("sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"),
        command=("python", "-c", "print('x')"),
        input_directory=tmp_path,
        output_directory=tmp_path / "out",
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.0,
        pid_limit=64,
        stdout_limit_bytes=8,
        stderr_limit_bytes=8,
    )

    executor._validate_request(request)


async def test_docker_subprocess_is_spawned_without_shell(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    executor = _build_executor(tmp_path)
    captured: dict[str, Any] = {}

    async def fake_create_subprocess_exec(*args: str, **kwargs: Any) -> _FakeProcess:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return _FakeProcess(stdout=b"ok\n")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    result = await executor._run_docker_command(
        ["docker", "version"],
        stdout_limit_bytes=8,
        stderr_limit_bytes=8,
        timeout_seconds=5,
        cancellation_event=None,
    )

    assert captured["args"] == ("docker", "version")
    assert "shell" not in captured["kwargs"]
    assert result.stdout_preview == "ok\n"


async def test_output_previews_are_truncated_correctly(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    executor = _build_executor(tmp_path)

    async def fake_create_subprocess_exec(*args: str, **kwargs: Any) -> _FakeProcess:
        del args, kwargs
        return _FakeProcess(stdout=b"1234567890", stderr=b"abcdefghij")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    result = await executor._run_docker_command(
        ["docker", "version"],
        stdout_limit_bytes=8,
        stderr_limit_bytes=8,
        timeout_seconds=5,
        cancellation_event=None,
    )

    assert result.stdout_preview == "12345678"
    assert result.stderr_preview == "abcdefgh"
    assert result.stdout_truncated is True
    assert result.stderr_truncated is True


async def test_workspace_cleanup_happens_after_failures(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    executor = _build_executor(tmp_path)
    request = _build_request(tmp_path, executor)

    async def failing_run(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise RuntimeError("boom")

    monkeypatch.setattr(executor, "_run_docker_command", failing_run)

    with pytest.raises(RuntimeError, match="boom"):
        await executor.execute(request)

    assert not (tmp_path / "workspaces").exists() or not any((tmp_path / "workspaces").iterdir())
