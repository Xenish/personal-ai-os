from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import pytest

from personal_ai_os.worker.sandbox import DockerSandboxExecutor, SandboxExecutionRequest


def _docker_test_image_reference() -> str:
    return os.environ.get("SANDBOX_TEST_IMAGE_REFERENCE", "python:3.12-alpine")


def _build_executor(tmp_path: Path) -> DockerSandboxExecutor:
    return DockerSandboxExecutor(
        workspace_root=tmp_path / "sandbox-workspaces",
        image_reference=_docker_test_image_reference(),
        timeout_seconds=5,
        memory_limit_mb=256,
        cpu_limit=1.0,
        pid_limit=64,
        tmpfs_size_mb=32,
        stdout_preview_limit_bytes=256,
        stderr_preview_limit_bytes=256,
        allow_mutable_image_for_tests=True,
    )


def _require_docker_and_test_image(executor: DockerSandboxExecutor) -> None:
    try:
        completed = subprocess.run(
            ["docker", "info"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        pytest.skip("docker CLI is unavailable")
    if completed.returncode != 0:
        pytest.skip("docker daemon is unavailable")

    image_check = subprocess.run(
        ["docker", "image", "inspect", executor._image_reference],
        check=False,
        capture_output=True,
        text=True,
    )
    if image_check.returncode != 0:
        pull = subprocess.run(
            ["docker", "pull", executor._image_reference],
            check=False,
            capture_output=True,
            text=True,
        )
        if pull.returncode != 0:
            pytest.skip(f"docker test image could not be provisioned: {executor._image_reference}")


def _make_request(
    *,
    tmp_path: Path,
    executor: DockerSandboxExecutor,
    command: tuple[str, ...],
    stdout_limit_bytes: int = 256,
    stderr_limit_bytes: int = 256,
) -> SandboxExecutionRequest:
    input_dir = tmp_path / f"input-{uuid.uuid4().hex}"
    output_dir = tmp_path / f"output-{uuid.uuid4().hex}"
    input_dir.mkdir(parents=True)
    return SandboxExecutionRequest(
        execution_id=uuid.uuid4(),
        image_reference=executor._image_reference,
        command=command,
        input_directory=input_dir,
        output_directory=output_dir,
        timeout_seconds=executor._timeout_seconds,
        memory_limit_mb=executor._memory_limit_mb,
        cpu_limit=executor._cpu_limit,
        pid_limit=executor._pid_limit,
        stdout_limit_bytes=stdout_limit_bytes,
        stderr_limit_bytes=stderr_limit_bytes,
    )


async def test_simple_command_completes_successfully(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=("python", "-c", "print('hello from sandbox')"),
    )

    result = await executor.execute(request)

    assert result.exit_code == 0
    assert result.termination_reason == "completed"
    assert "hello from sandbox" in result.stdout_preview


async def test_non_zero_exit_is_reported_correctly(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=("python", "-c", "import sys; print('bad'); sys.exit(7)"),
    )

    result = await executor.execute(request)

    assert result.exit_code == 7
    assert result.termination_reason == "non_zero_exit"
    assert "bad" in result.stdout_preview


async def test_infinite_command_is_terminated_by_timeout(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=("python", "-c", "import time\nwhile True:\n    time.sleep(1)"),
    )

    result = await executor.execute(request)

    assert result.exit_code is None
    assert result.termination_reason == "timeout"
    assert result.timed_out is True


async def test_container_has_no_network_connectivity(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    script = (
        "from pathlib import Path\n"
        "lines = Path('/proc/net/route').read_text().strip().splitlines()\n"
        "print(len(lines))\n"
        "raise SystemExit(0 if len(lines) <= 1 else 1)\n"
    )
    request = _make_request(tmp_path=tmp_path, executor=executor, command=("python", "-c", script))

    result = await executor.execute(request)

    assert result.exit_code == 0
    assert result.termination_reason == "completed"


async def test_root_filesystem_write_attempt_fails(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    script = (
        "from pathlib import Path\n"
        "try:\n"
        "    Path('/rootfs-check.txt').write_text('x', encoding='utf-8')\n"
        "except OSError:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n"
    )
    request = _make_request(tmp_path=tmp_path, executor=executor, command=("python", "-c", script))

    result = await executor.execute(request)

    assert result.exit_code == 0


async def test_input_directory_cannot_be_modified(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=(
            "python",
            "-c",
            (
                "from pathlib import Path\n"
                "try:\n"
                "    Path('/job/input/nope.txt').write_text('x', encoding='utf-8')\n"
                "except OSError:\n"
                "    raise SystemExit(0)\n"
                "raise SystemExit(1)\n"
            ),
        ),
    )

    result = await executor.execute(request)

    assert result.exit_code == 0


async def test_output_directory_can_be_written(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=(
            "python",
            "-c",
            (
                "from pathlib import Path\n"
                "Path('/job/output/result.txt').write_text('done', encoding='utf-8')\n"
            ),
        ),
    )

    result = await executor.execute(request)

    assert result.exit_code == 0
    assert [item.logical_path for item in result.output_files] == ["result.txt"]
    assert (request.output_directory / "result.txt").read_text(encoding="utf-8") == "done"


async def test_host_home_is_not_visible(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    host_home = Path.home().as_posix()
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=(
            "python",
            "-c",
            (f"import os\nraise SystemExit(1 if os.path.exists({host_home!r}) else 0)\n"),
        ),
    )

    result = await executor.execute(request)

    assert result.exit_code == 0


async def test_environment_secrets_are_not_inherited(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("PERSONAL_AI_OS_TEST_SECRET", "super-secret")
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=(
            "python",
            "-c",
            (
                "import os\n"
                "raise SystemExit(1 if os.environ.get('PERSONAL_AI_OS_TEST_SECRET') else 0)\n"
            ),
        ),
    )

    result = await executor.execute(request)

    assert result.exit_code == 0


async def test_excessive_stdout_is_bounded_and_truncated(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=("python", "-c", "print('A' * 2048)"),
        stdout_limit_bytes=128,
    )

    result = await executor.execute(request)

    assert result.exit_code == 0
    assert len(result.stdout_preview.encode("utf-8")) == 128
    assert result.stdout_truncated is True


async def test_container_is_removed_after_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    container_name = f"sandbox-success-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(executor, "_build_container_name", lambda execution_id: container_name)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=("python", "-c", "print('ok')"),
    )

    result = await executor.execute(request)
    inspect = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name={container_name}", "--format", "{{.Names}}"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.exit_code == 0
    assert inspect.stdout.strip() == ""


async def test_container_is_removed_after_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    container_name = f"sandbox-timeout-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(executor, "_build_container_name", lambda execution_id: container_name)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=("python", "-c", "import time\nwhile True:\n    time.sleep(1)"),
    )

    result = await executor.execute(request)
    inspect = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name={container_name}", "--format", "{{.Names}}"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.termination_reason == "timeout"
    assert inspect.stdout.strip() == ""


async def test_workspace_is_removed_after_result_handling(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    _require_docker_and_test_image(executor)
    request = _make_request(
        tmp_path=tmp_path,
        executor=executor,
        command=("python", "-c", "print('ok')"),
    )

    await executor.execute(request)

    workspace_root = tmp_path / "sandbox-workspaces"
    assert not workspace_root.exists() or not any(workspace_root.iterdir())


async def test_symlink_input_is_rejected(tmp_path: Path) -> None:
    executor = _build_executor(tmp_path)
    input_dir = tmp_path / "symlink-input"
    output_dir = tmp_path / "output"
    input_dir.mkdir(parents=True)
    target = tmp_path / "real-file.txt"
    target.write_text("hi", encoding="utf-8")
    (input_dir / "link.txt").symlink_to(target)
    request = SandboxExecutionRequest(
        execution_id=uuid.uuid4(),
        image_reference=executor._image_reference,
        command=("python", "-c", "print('never runs')"),
        input_directory=input_dir,
        output_directory=output_dir,
        timeout_seconds=executor._timeout_seconds,
        memory_limit_mb=executor._memory_limit_mb,
        cpu_limit=executor._cpu_limit,
        pid_limit=executor._pid_limit,
        stdout_limit_bytes=128,
        stderr_limit_bytes=128,
    )

    with pytest.raises(ValueError, match="symlink"):
        await executor.execute(request)
