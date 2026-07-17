from __future__ import annotations

import asyncio
import importlib.util
import json
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from personal_ai_os.worker_agent.profiles.models import RuntimeLaunchConfiguration
from personal_ai_os.worker_agent.supervisor import (
    IpcCommand,
    IpcRequest,
    IpcResponse,
    RestartPolicy,
    SupervisorConfiguration,
    SupervisorError,
    SupervisorErrorCode,
    SupervisorLockManager,
    SupervisorState,
    UnixSocketSupervisorClient,
    UnixSocketSupervisorServer,
    WorkerSupervisor,
)

_CLI_PATH = Path(__file__).resolve().parents[2] / "apps" / "worker_agent_supervisor" / "main.py"
_CLI_SPEC = importlib.util.spec_from_file_location("worker_agent_supervisor_main", _CLI_PATH)
if _CLI_SPEC is None or _CLI_SPEC.loader is None:
    raise RuntimeError("worker agent supervisor CLI module could not be loaded")
supervisor_cli_main = importlib.util.module_from_spec(_CLI_SPEC)
_CLI_SPEC.loader.exec_module(supervisor_cli_main)


class FakeProfileManager:
    def __init__(self, launch: RuntimeLaunchConfiguration | Exception) -> None:
        self._launch = launch
        self.requested_profile_ids: list[str] = []

    def get_default_profile(self) -> Any:
        return type("DefaultProfile", (), {"profile_id": "default"})()

    def build_runtime_launch_configuration(
        self,
        profile_id: str | None = None,
    ) -> RuntimeLaunchConfiguration:
        self.requested_profile_ids.append(profile_id or "default")
        if isinstance(self._launch, Exception):
            raise self._launch
        return self._launch


class FakeReader:
    def __init__(self, lines: list[str]) -> None:
        self._lines = deque(line.encode("utf-8") + b"\n" for line in lines)

    async def readline(self) -> bytes:
        if not self._lines:
            await asyncio.sleep(0)
            return b""
        return self._lines.popleft()


class FakeProcess:
    def __init__(
        self,
        *,
        pid: int = 1234,
        stdout_lines: list[str] | None = None,
        stderr_lines: list[str] | None = None,
    ) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.stdout = FakeReader(stdout_lines or [])
        self.stderr = FakeReader(stderr_lines or [])
        self._waiter: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        self.sent_signals: list[int] = []
        self.killed = False

    async def wait(self) -> int:
        return await self._waiter

    def send_signal(self, signal_number: int) -> None:
        self.sent_signals.append(signal_number)

    def kill(self) -> None:
        self.killed = True
        self.sent_signals.append(9)
        self.exit(-9)

    def exit(self, return_code: int) -> None:
        self.returncode = return_code
        if not self._waiter.done():
            self._waiter.set_result(return_code)


class FakeLauncher:
    def __init__(self, process: FakeProcess | Exception) -> None:
        self._process = process
        self.calls: list[dict[str, Any]] = []

    async def launch(
        self,
        *,
        argv: list[str] | tuple[str, ...],
        cwd: str,
        env: dict[str, str],
    ) -> FakeProcess:
        self.calls.append({"argv": list(argv), "cwd": cwd, "env": dict(env)})
        if isinstance(self._process, Exception):
            raise self._process
        return self._process


class SequenceLauncher:
    def __init__(self, processes: list[FakeProcess]) -> None:
        self._processes = deque(processes)
        self.calls: list[dict[str, Any]] = []

    async def launch(
        self,
        *,
        argv: list[str] | tuple[str, ...],
        cwd: str,
        env: dict[str, str],
    ) -> FakeProcess:
        self.calls.append({"argv": list(argv), "cwd": cwd, "env": dict(env)})
        if not self._processes:
            raise RuntimeError("no fake processes remaining")
        return self._processes.popleft()


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


async def _fast_sleep(_: float) -> None:
    await asyncio.sleep(0)


def _build_launch(tmp_path: Path) -> RuntimeLaunchConfiguration:
    return RuntimeLaunchConfiguration(
        selected_profile_id="primary",
        command=("python", "-m", "apps.worker_agent.main"),
        cwd=str(tmp_path / "repo"),
        redacted_environment={
            "CORE_API_BASE_URL": "https://core.example.com",
            "WORKER_ID": "00000000-0000-0000-0000-000000000111",
            "WORKER_BEARER_TOKEN": "<redacted>",
        },
        graceful_shutdown_timeout_seconds=1,
        restart_eligible=True,
        restart_reason="manual_profile_launch",
        _private_subprocess_environment={
            "CORE_API_BASE_URL": "https://core.example.com",
            "WORKER_ID": "00000000-0000-0000-0000-000000000111",
            "WORKER_BEARER_TOKEN": "worker-secret",
        },
    )


def _build_configuration(tmp_path: Path) -> SupervisorConfiguration:
    runtime_dir = tmp_path / "runtime"
    return SupervisorConfiguration(
        profile_id="primary",
        startup_grace_period_seconds=0,
        graceful_shutdown_timeout_seconds=0,
        runtime_directory=str(runtime_dir),
        socket_path=str(runtime_dir / "worker-supervisor.sock"),
        lock_path=str(runtime_dir / "worker-supervisor.lock"),
        restart_policy=RestartPolicy(
            initial_delay_seconds=0,
            multiplier=2,
            maximum_delay_seconds=1,
            maximum_consecutive_attempts=2,
            stable_running_reset_window_seconds=300,
        ),
    )


async def test_supervisor_initial_state_is_stopped(tmp_path: Path) -> None:
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        sleep=_fast_sleep,
    )

    status = await supervisor.get_status()

    assert status.state is SupervisorState.STOPPED


async def test_supervisor_start_success(tmp_path: Path) -> None:
    process = FakeProcess(stdout_lines=["worker token=secret"])
    launcher = FakeLauncher(process)
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        process_launcher=launcher,
        sleep=_fast_sleep,
    )

    result = await supervisor.start()
    status = await supervisor.wait_until_running(timeout_seconds=1)

    assert result.ok is True
    assert launcher.calls[0]["argv"] == ["python", "-m", "apps.worker_agent.main"]
    assert launcher.calls[0]["env"]["WORKER_BEARER_TOKEN"] == "worker-secret"
    assert status.state is SupervisorState.RUNNING
    assert "worker-secret" not in json.dumps(status.model_dump(mode="json"))


async def test_duplicate_start_is_idempotent(tmp_path: Path) -> None:
    process = FakeProcess()
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        process_launcher=FakeLauncher(process),
        sleep=_fast_sleep,
    )

    await supervisor.start()
    second = await supervisor.start()

    assert second.ok is True
    assert second.status.state in {SupervisorState.STARTING, SupervisorState.RUNNING}


async def test_stop_while_stopped_is_idempotent(tmp_path: Path) -> None:
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        sleep=_fast_sleep,
    )

    result = await supervisor.stop()

    assert result.ok is True
    assert result.state is SupervisorState.STOPPED


async def test_stop_sends_signal_and_stops_without_restart(tmp_path: Path) -> None:
    process = FakeProcess()
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        process_launcher=FakeLauncher(process),
        sleep=_fast_sleep,
    )
    await supervisor.start()
    process.exit(0)

    result = await supervisor.stop()

    assert result.ok is True
    assert process.sent_signals
    assert (await supervisor.get_status()).state is SupervisorState.STOPPED


async def test_unexpected_crash_triggers_restart_and_backoff(tmp_path: Path) -> None:
    process = FakeProcess()
    launcher = FakeLauncher(process)
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        process_launcher=launcher,
        sleep=_fast_sleep,
    )
    await supervisor.start()
    process.exit(2)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    status = await supervisor.get_status()

    assert status.restart_count >= 1
    assert status.state in {
        SupervisorState.RESTARTING,
        SupervisorState.RUNNING,
        SupervisorState.BACKOFF,
    }


async def test_restart_limit_reached_moves_to_failed(tmp_path: Path) -> None:
    processes = [FakeProcess(pid=2001), FakeProcess(pid=2002)]
    launcher = SequenceLauncher(processes)
    configuration = _build_configuration(tmp_path).model_copy(
        update={
            "restart_policy": RestartPolicy(
                initial_delay_seconds=0,
                multiplier=2,
                maximum_delay_seconds=1,
                maximum_consecutive_attempts=1,
                stable_running_reset_window_seconds=300,
            )
        }
    )
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=configuration,
        process_launcher=launcher,
        sleep=_fast_sleep,
    )
    await supervisor.start()
    processes[0].exit(1)
    await asyncio.sleep(0)
    processes[1].exit(1)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    status = await supervisor.get_status()

    assert status.state is SupervisorState.FAILED


async def test_disable_and_enable_restarts(tmp_path: Path) -> None:
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        sleep=_fast_sleep,
    )

    disabled = await supervisor.disable_restarts()
    enabled = await supervisor.enable_restarts()

    assert disabled.ok is True
    assert enabled.ok is True
    assert (await supervisor.get_status()).restarts_enabled is True


async def test_missing_profile_maps_to_typed_error(tmp_path: Path) -> None:
    from personal_ai_os.worker_agent.profiles import WorkerProfileError, WorkerProfileErrorCode

    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(
            WorkerProfileError(
                code=WorkerProfileErrorCode.PROFILE_NOT_FOUND,
                message="profile not found",
            )
        ),
        configuration=_build_configuration(tmp_path),
        sleep=_fast_sleep,
    )

    with pytest.raises(SupervisorError) as exc_info:
        await supervisor.start()

    assert exc_info.value.code is SupervisorErrorCode.PROFILE_NOT_FOUND


async def test_spawn_failure_maps_to_typed_error(tmp_path: Path) -> None:
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        process_launcher=FakeLauncher(RuntimeError("spawn failed")),
        sleep=_fast_sleep,
    )

    with pytest.raises(SupervisorError) as exc_info:
        await supervisor.start()

    assert exc_info.value.code is SupervisorErrorCode.PROCESS_SPAWN_FAILED


async def test_logs_are_bounded_and_redacted(tmp_path: Path) -> None:
    process = FakeProcess(stdout_lines=["token=secret-one", "token=secret-two"])
    configuration = _build_configuration(tmp_path).model_copy(update={"child_log_line_limit": 1})
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=configuration,
        process_launcher=FakeLauncher(process),
        sleep=_fast_sleep,
    )

    await supervisor.start()
    await asyncio.sleep(0)
    logs = (await supervisor.get_status()).recent_logs

    assert len(logs) == 1
    assert "secret-two" not in logs[0]
    assert "<redacted>" in logs[0]


async def test_wait_until_running_returns_status(tmp_path: Path) -> None:
    process = FakeProcess()
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=_build_configuration(tmp_path),
        process_launcher=FakeLauncher(process),
        sleep=_fast_sleep,
    )

    await supervisor.start()
    status = await supervisor.wait_until_running(timeout_seconds=1)

    assert status.state is SupervisorState.RUNNING


async def test_run_does_not_exit_immediately_and_starts_child(tmp_path: Path) -> None:
    process = FakeProcess()
    launcher = FakeLauncher(process)
    configuration = _build_configuration(tmp_path).model_copy(
        update={
            "socket_path": str(Path.cwd() / "paos-run-test.sock"),
        }
    )
    socket_path = Path(configuration.socket_path)
    if socket_path.exists():
        socket_path.unlink()
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=configuration,
        process_launcher=launcher,
        sleep=_fast_sleep,
    )

    run_task = asyncio.create_task(supervisor.run(profile_id="primary"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert not run_task.done()
    assert socket_path.exists()
    assert len(launcher.calls) == 1

    await supervisor.shutdown_supervisor()
    await asyncio.wait_for(run_task, timeout=1)
    socket_path.unlink(missing_ok=True)


async def test_run_survives_worker_exit_until_explicit_shutdown(tmp_path: Path) -> None:
    process = FakeProcess()
    launcher = FakeLauncher(process)
    configuration = _build_configuration(tmp_path).model_copy(
        update={
            "socket_path": str(Path.cwd() / "paos-run-test-2.sock"),
        }
    )
    socket_path = Path(configuration.socket_path)
    if socket_path.exists():
        socket_path.unlink()
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=configuration,
        process_launcher=launcher,
        sleep=_fast_sleep,
    )

    run_task = asyncio.create_task(supervisor.run(profile_id="primary"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    process.exit(1)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert not run_task.done()

    await supervisor.shutdown_supervisor()
    await asyncio.wait_for(run_task, timeout=1)
    assert not socket_path.exists()


async def test_ipc_server_handles_status_and_malformed_request(tmp_path: Path) -> None:
    async def handler(request: IpcRequest) -> IpcResponse:
        return IpcResponse(ok=True, result={"command": request.command.value})

    socket_path = Path.cwd() / "paos-test.sock"
    if socket_path.exists():
        socket_path.unlink()
    server = UnixSocketSupervisorServer(
        socket_path=socket_path,
        request_limit_bytes=128,
        response_limit_bytes=512,
        request_handler=handler,
    )
    await server.start()
    client = UnixSocketSupervisorClient(socket_path=socket_path, response_limit_bytes=512)

    response = await client.send(IpcRequest(schema_version=1, command=IpcCommand.STATUS))

    assert response.ok is True
    bad_reader, bad_writer = await asyncio.open_unix_connection(str(socket_path))
    bad_writer.write(b"{")
    await bad_writer.drain()
    bad_writer.write_eof()
    malformed = await bad_reader.read(512)
    bad_writer.close()
    await bad_writer.wait_closed()
    await server.close()

    payload = json.loads(malformed.decode("utf-8"))
    assert response.result == {"command": "status"}
    assert payload["ok"] is False


async def test_shutdown_ipc_returns_ack_before_cleanup(tmp_path: Path) -> None:
    process = FakeProcess()
    configuration = _build_configuration(tmp_path).model_copy(
        update={"socket_path": str(Path.cwd() / "paos-shutdown-test.sock")}
    )
    socket_path = Path(configuration.socket_path)
    lock_path = Path(configuration.lock_path)
    socket_path.unlink(missing_ok=True)
    supervisor = WorkerSupervisor(
        profile_manager=FakeProfileManager(_build_launch(tmp_path)),
        configuration=configuration,
        process_launcher=FakeLauncher(process),
        sleep=_fast_sleep,
    )

    run_task = asyncio.create_task(supervisor.run(profile_id="primary"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    client = UnixSocketSupervisorClient(socket_path=socket_path, response_limit_bytes=512)

    response = await client.send(IpcRequest(schema_version=1, command=IpcCommand.SHUTDOWN))

    assert response.ok is True
    assert response.result is not None
    await asyncio.wait_for(run_task, timeout=1)
    assert process.sent_signals
    assert not socket_path.exists()

    manager = SupervisorLockManager()
    second_lock = manager.acquire(lock_path)
    second_lock.release()


async def test_ipc_client_maps_missing_socket_to_typed_error(tmp_path: Path) -> None:
    client = UnixSocketSupervisorClient(
        socket_path=tmp_path / "missing.sock",
        response_limit_bytes=512,
    )

    with pytest.raises(SupervisorError) as exc_info:
        await client.send(IpcRequest(schema_version=1, command=IpcCommand.STATUS))

    assert exc_info.value.code is SupervisorErrorCode.IPC_SOCKET_MISSING


async def test_lock_manager_blocks_second_acquire(tmp_path: Path) -> None:
    manager = SupervisorLockManager()
    lock_path = tmp_path / "worker.lock"
    first = manager.acquire(lock_path)

    with pytest.raises(SupervisorError) as exc_info:
        manager.acquire(lock_path)

    assert exc_info.value.code is SupervisorErrorCode.SUPERVISOR_LOCKED
    first.release()


def test_cli_parser_supports_run() -> None:
    parser = supervisor_cli_main.build_parser()

    args = parser.parse_args(["run", "--profile", "primary"])

    assert args.command == "run"
    assert args.profile == "primary"
