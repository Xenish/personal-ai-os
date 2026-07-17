from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from personal_ai_os.worker_agent.diagnostics.redaction import redact_string
from personal_ai_os.worker_agent.profiles import WorkerProfileError, WorkerProfileManager
from personal_ai_os.worker_agent.profiles.models import (
    RuntimeLaunchConfiguration,
    WorkerProfileId,
)
from personal_ai_os.worker_agent.supervisor.errors import (
    SupervisorError,
    SupervisorErrorCode,
)
from personal_ai_os.worker_agent.supervisor.ipc import UnixSocketSupervisorServer
from personal_ai_os.worker_agent.supervisor.locks import (
    SupervisorLockHandle,
    SupervisorLockManager,
)
from personal_ai_os.worker_agent.supervisor.models import (
    IpcCommand,
    IpcHandlerResult,
    IpcRequest,
    IpcResponse,
    RuntimeState,
    SupervisorCommandResult,
    SupervisorConfiguration,
    SupervisorEvent,
    SupervisorHealth,
    SupervisorProcessInfo,
    SupervisorState,
    SupervisorStatus,
)
from personal_ai_os.worker_agent.supervisor.process import (
    AsyncioProcessLauncher,
    DefaultProcessSignaler,
    ProcessHandle,
    ProcessLauncher,
    ProcessSignaler,
)


class Clock(Protocol):
    def __call__(self) -> datetime: ...


@dataclass(slots=True)
class _ChildContext:
    process: ProcessHandle
    launch_configuration: RuntimeLaunchConfiguration
    monitor_task: asyncio.Task[None]
    readiness_task: asyncio.Task[None]
    stdout_task: asyncio.Task[None]
    stderr_task: asyncio.Task[None]
    intentional_stop: bool = False


class WorkerSupervisor:
    def __init__(
        self,
        *,
        profile_manager: WorkerProfileManager,
        configuration: SupervisorConfiguration,
        process_launcher: ProcessLauncher | None = None,
        process_signaler: ProcessSignaler | None = None,
        lock_manager: SupervisorLockManager | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._profile_manager = profile_manager
        self._configuration = configuration
        self._process_launcher = process_launcher or AsyncioProcessLauncher()
        self._process_signaler = process_signaler or DefaultProcessSignaler()
        self._lock_manager = lock_manager or SupervisorLockManager()
        self._sleep = sleep or asyncio.sleep
        self._clock = clock or (lambda: datetime.now(UTC))
        self._state = RuntimeState(
            selected_profile_id=configuration.profile_id,
        )
        self._events: deque[str] = deque(maxlen=configuration.log_tail_line_limit)
        self._logs: deque[str] = deque(maxlen=configuration.child_log_line_limit)
        self._lock = asyncio.Lock()
        self._state_changed = asyncio.Condition()
        self._child: _ChildContext | None = None
        self._restart_task: asyncio.Task[None] | None = None
        self._ipc_server: UnixSocketSupervisorServer | None = None
        self._lock_handle: SupervisorLockHandle | None = None
        self._shutdown_requested = False
        self._shutdown_event = asyncio.Event()
        self._shutdown_complete_event = asyncio.Event()
        self._shutdown_complete_event.set()

    async def run(self, *, profile_id: str | None = None) -> None:
        async with self._lock:
            if self._lock_handle is not None:
                raise SupervisorError(
                    code=SupervisorErrorCode.SUPERVISOR_ALREADY_RUNNING,
                    message="supervisor is already running",
                )
            self._lock_handle = self._lock_manager.acquire(Path(self._configuration.lock_path))
            if profile_id is not None:
                self._state.selected_profile_id = profile_id
            self._ipc_server = UnixSocketSupervisorServer(
                socket_path=Path(self._configuration.socket_path),
                request_limit_bytes=self._configuration.ipc_max_request_bytes,
                response_limit_bytes=self._configuration.ipc_max_response_bytes,
                request_handler=self._handle_ipc_request,
            )
            await self._ipc_server.start()
            self._record_event("supervisor_start_requested", "Supervisor event loop started.")
        try:
            if profile_id is not None:
                await self.start(profile_id=profile_id)
            await self._shutdown_event.wait()
        finally:
            await self.shutdown_supervisor()

    async def start(self, profile_id: str | None = None) -> SupervisorCommandResult:
        async with self._lock:
            if self._shutdown_requested:
                raise SupervisorError(
                    code=SupervisorErrorCode.SUPERVISOR_SHUTDOWN,
                    message="supervisor is shutting down",
                )
            if self._child is not None and self._state.state in {
                SupervisorState.STARTING,
                SupervisorState.RUNNING,
            }:
                return self._result("Supervisor already running.", ok=True)
            if self._state.state is SupervisorState.DISABLED:
                raise SupervisorError(
                    code=SupervisorErrorCode.SUPERVISOR_DISABLED,
                    message="supervisor restarts are disabled",
                )
            selected_profile_id = profile_id or self._state.selected_profile_id
            if selected_profile_id is None:
                selected_profile_id = self._profile_manager.get_default_profile().profile_id
            self._state.selected_profile_id = selected_profile_id
            self._state.state = SupervisorState.STARTING
            self._state.last_error_code = None
            await self._notify_state_change()
            launch = self._build_launch_configuration(selected_profile_id)
            await self._spawn_child(launch)
            self._record_event("worker_process_spawned", "Worker process spawned.")
            return self._result("Worker process start requested.", ok=True)

    async def stop(self) -> SupervisorCommandResult:
        async with self._lock:
            if self._child is None:
                self._state.state = SupervisorState.STOPPED
                await self._notify_state_change()
                return self._result("Supervisor already stopped.", ok=True)
            self._state.state = SupervisorState.STOPPING
            self._child.intentional_stop = True
            self._state.restarts_enabled = False
            child = self._child
            await self._notify_state_change()
        await self._terminate_child(child, allow_force_kill=True)
        async with self._lock:
            if self._state.state is not SupervisorState.FAILED:
                self._state.state = SupervisorState.STOPPED
            await self._notify_state_change()
        return self._result("Worker process stopped.", ok=True)

    async def restart(self) -> SupervisorCommandResult:
        await self.stop()
        async with self._lock:
            self._state.restarts_enabled = True
            self._state.state = SupervisorState.RESTARTING
            await self._notify_state_change()
            profile_id = self._state.selected_profile_id
        return await self.start(profile_id=profile_id)

    async def get_status(self) -> SupervisorStatus:
        async with self._lock:
            return self._build_status()

    async def wait_until_running(self, timeout_seconds: float | None = None) -> SupervisorStatus:
        return await self._wait_for_states({SupervisorState.RUNNING}, timeout_seconds)

    async def wait_until_stopped(self, timeout_seconds: float | None = None) -> SupervisorStatus:
        return await self._wait_for_states(
            {SupervisorState.STOPPED, SupervisorState.FAILED, SupervisorState.CRASHED},
            timeout_seconds,
        )

    async def disable_restarts(self) -> SupervisorCommandResult:
        async with self._lock:
            self._state.restarts_enabled = False
            if self._state.state is SupervisorState.RUNNING:
                self._state.state = SupervisorState.DISABLED
            await self._notify_state_change()
            return self._result("Supervisor restarts disabled.", ok=True)

    async def enable_restarts(self) -> SupervisorCommandResult:
        async with self._lock:
            self._state.restarts_enabled = True
            if self._state.state is SupervisorState.DISABLED:
                self._state.state = SupervisorState.STOPPED
            await self._notify_state_change()
            return self._result("Supervisor restarts enabled.", ok=True)

    async def shutdown_supervisor(self) -> SupervisorCommandResult:
        async with self._lock:
            already_requested = self._shutdown_requested
            if already_requested:
                shutdown_complete_event = self._shutdown_complete_event
                child = None
                restart_task = None
                ipc_server = None
                lock_handle = None
            else:
                self._shutdown_requested = True
                self._shutdown_event.set()
                self._shutdown_complete_event.clear()
                shutdown_complete_event = self._shutdown_complete_event
                child = self._child
                restart_task = self._restart_task
                ipc_server = self._ipc_server
                lock_handle = self._lock_handle
                self._restart_task = None
                self._ipc_server = None
                self._lock_handle = None
        if already_requested:
            await shutdown_complete_event.wait()
            return self._result("Supervisor already shut down.", ok=True)
        if child is not None:
            child.intentional_stop = True
            await self._terminate_child(child, allow_force_kill=True)
        if restart_task is not None:
            restart_task.cancel()
        if ipc_server is not None:
            await ipc_server.close()
        Path(self._configuration.socket_path).unlink(missing_ok=True)
        if lock_handle is not None:
            lock_handle.release()
        async with self._lock:
            self._state.state = SupervisorState.STOPPED
            await self._notify_state_change()
        self._shutdown_complete_event.set()
        self._record_event("supervisor_shutdown", "Supervisor shutdown completed.")
        return self._result("Supervisor shut down.", ok=True)

    def health(self) -> SupervisorHealth:
        return SupervisorHealth(
            socket_path=self._configuration.socket_path,
            lock_path=self._configuration.lock_path,
            ipc_schema_version=self._configuration.ipc_schema_version,
            restarts_enabled=self._state.restarts_enabled,
            state=self._state.state,
        )

    async def _spawn_child(self, launch: RuntimeLaunchConfiguration) -> None:
        try:
            process = await self._process_launcher.launch(
                argv=launch.command,
                cwd=launch.cwd,
                env=launch.private_subprocess_environment,
            )
        except WorkerProfileError as exc:
            raise self._map_profile_error(exc) from exc
        except Exception as exc:
            raise SupervisorError(
                code=SupervisorErrorCode.PROCESS_SPAWN_FAILED,
                message="worker process could not be spawned",
            ) from exc
        if process.stdout is None or process.stderr is None:
            raise SupervisorError(
                code=SupervisorErrorCode.PROCESS_SPAWN_FAILED,
                message="worker process pipes were not created",
            )
        self._state.pid = process.pid
        self._state.started_at = self._clock()
        self._state.worker_id = launch.redacted_environment.get("WORKER_ID")
        self._state.agent_version = None
        self._state.redacted_command_summary = list(launch.command)
        stdout_task = asyncio.create_task(self._collect_output("stdout", process.stdout))
        stderr_task = asyncio.create_task(self._collect_output("stderr", process.stderr))
        monitor_task = asyncio.create_task(self._monitor_child(process))
        readiness_task = asyncio.create_task(self._mark_ready_after_grace_period(process))
        self._child = _ChildContext(
            process=process,
            launch_configuration=launch,
            monitor_task=monitor_task,
            readiness_task=readiness_task,
            stdout_task=stdout_task,
            stderr_task=stderr_task,
        )

    async def _terminate_child(
        self,
        child: _ChildContext,
        *,
        allow_force_kill: bool,
    ) -> None:
        self._record_event("worker_stop_requested", "Worker stop requested.")
        self._process_signaler.terminate(child.process)
        try:
            await asyncio.wait_for(
                child.process.wait(),
                timeout=self._configuration.graceful_shutdown_timeout_seconds,
            )
        except TimeoutError as exc:
            if not allow_force_kill:
                raise SupervisorError(
                    code=SupervisorErrorCode.PROCESS_STOP_TIMEOUT,
                    message="worker process did not stop in time",
                ) from exc
            self._process_signaler.force_kill(child.process)
            self._record_event("worker_force_killed", "Worker process force killed.")
            await child.process.wait()
        await self._clear_child(child)

    async def _monitor_child(self, process: ProcessHandle) -> None:
        return_code = await process.wait()
        exited_at = self._clock()
        async with self._lock:
            child = self._child
            if child is None or child.process is not process:
                return
            intentional_stop = child.intentional_stop
            self._state.last_exit_at = exited_at
            self._state.last_exit_code = return_code
            self._state.pid = None
            await self._clear_child(child)
            if intentional_stop:
                self._state.state = SupervisorState.STOPPED
                await self._notify_state_change()
                return
            self._record_event(
                "worker_exit_detected",
                f"Worker process exited with code {return_code}.",
            )
            if self._should_reset_restart_counter():
                self._state.consecutive_restart_count = 0
            self._state.consecutive_restart_count += 1
            if not self._state.restarts_enabled:
                self._state.state = SupervisorState.CRASHED
                await self._notify_state_change()
                return
            policy = self._configuration.restart_policy
            if self._state.consecutive_restart_count > policy.maximum_consecutive_attempts:
                self._state.state = SupervisorState.FAILED
                self._state.last_error_code = SupervisorErrorCode.RESTART_LIMIT_REACHED.value
                self._record_event("restart_limit_reached", "Supervisor restart limit reached.")
                await self._notify_state_change()
                return
            delay = min(
                policy.initial_delay_seconds
                * (policy.multiplier ** max(self._state.consecutive_restart_count - 1, 0)),
                policy.maximum_delay_seconds,
            )
            self._state.restart_count += 1
            self._state.next_restart_at = exited_at + timedelta(seconds=delay)
            self._state.state = SupervisorState.BACKOFF
            await self._notify_state_change()
            self._record_event("restart_scheduled", f"Worker restart scheduled in {delay} seconds.")
            self._restart_task = asyncio.create_task(self._restart_after_delay(delay))

    async def _restart_after_delay(self, delay_seconds: float) -> None:
        await self._sleep(delay_seconds)
        async with self._lock:
            if self._shutdown_requested or not self._state.restarts_enabled:
                return
            profile_id = self._state.selected_profile_id
            self._state.state = SupervisorState.RESTARTING
            await self._notify_state_change()
        await self.start(profile_id=profile_id)

    async def _mark_ready_after_grace_period(self, process: ProcessHandle) -> None:
        await self._sleep(self._configuration.startup_grace_period_seconds)
        async with self._lock:
            child = self._child
            if child is None or child.process is not process:
                return
            if process.returncode is not None:
                self._state.state = SupervisorState.CRASHED
                self._state.last_error_code = SupervisorErrorCode.PROCESS_EXITED_EARLY.value
                await self._notify_state_change()
                return
            self._state.state = (
                SupervisorState.DISABLED
                if not self._state.restarts_enabled
                else SupervisorState.RUNNING
            )
            self._record_event("worker_ready", "Worker process passed startup grace period.")
            await self._notify_state_change()

    async def _collect_output(
        self,
        stream_name: str,
        reader: asyncio.StreamReader,
    ) -> None:
        while True:
            chunk = await reader.readline()
            if not chunk:
                return
            line = redact_string(
                chunk.decode("utf-8", errors="replace").rstrip(),
                home_directory=Path(self._configuration.runtime_directory),
            )
            if line:
                self._logs.append(f"{stream_name}: {line}")

    async def _clear_child(self, child: _ChildContext) -> None:
        if self._child is child:
            self._child = None
        for task in (child.readiness_task, child.stdout_task, child.stderr_task):
            task.cancel()

    async def _wait_for_states(
        self,
        target_states: set[SupervisorState],
        timeout_seconds: float | None,
    ) -> SupervisorStatus:
        async def _await_state() -> SupervisorStatus:
            async with self._state_changed:
                while self._state.state not in target_states:
                    await self._state_changed.wait()
                return self._build_status()

        if timeout_seconds is None:
            return await _await_state()
        try:
            return await asyncio.wait_for(_await_state(), timeout=timeout_seconds)
        except TimeoutError as exc:
            raise SupervisorError(
                code=SupervisorErrorCode.PROCESS_START_TIMEOUT,
                message="supervisor state wait timed out",
            ) from exc

    async def _handle_ipc_request(self, request: IpcRequest) -> IpcHandlerResult | IpcResponse:
        try:
            if request.schema_version != self._configuration.ipc_schema_version:
                raise SupervisorError(
                    code=SupervisorErrorCode.IPC_PROTOCOL_ERROR,
                    message="IPC schema version is unsupported",
                )
            if request.command is IpcCommand.STATUS:
                result = (await self.get_status()).model_dump(mode="json")
            elif request.command is IpcCommand.START:
                result = (await self.start(request.profile_id)).model_dump(mode="json")
            elif request.command is IpcCommand.STOP:
                result = (await self.stop()).model_dump(mode="json")
            elif request.command is IpcCommand.RESTART:
                result = (await self.restart()).model_dump(mode="json")
            elif request.command is IpcCommand.DISABLE_RESTARTS:
                result = (await self.disable_restarts()).model_dump(mode="json")
            elif request.command is IpcCommand.ENABLE_RESTARTS:
                result = (await self.enable_restarts()).model_dump(mode="json")
            else:
                result = {
                    "detail": "Supervisor shutdown requested.",
                }
                return IpcHandlerResult(
                    response=IpcResponse(ok=True, result=result),
                    after_response=self.shutdown_supervisor,
                )
            return IpcResponse(ok=True, result=result)
        except SupervisorError as exc:
            return IpcResponse(ok=False, error=exc.to_public_model().model_dump(mode="json"))

    def _should_reset_restart_counter(self) -> bool:
        started_at = self._state.started_at
        if started_at is None:
            return False
        return (self._clock() - started_at).total_seconds() >= (
            self._configuration.restart_policy.stable_running_reset_window_seconds
        )

    def _build_launch_configuration(self, profile_id: str) -> RuntimeLaunchConfiguration:
        try:
            return self._profile_manager.build_runtime_launch_configuration(
                WorkerProfileId(profile_id)
            )
        except WorkerProfileError as exc:
            raise self._map_profile_error(exc) from exc

    def _map_profile_error(self, error: WorkerProfileError) -> SupervisorError:
        code_map = {
            "PROFILE_NOT_FOUND": SupervisorErrorCode.PROFILE_NOT_FOUND,
            "CREDENTIAL_NOT_FOUND": SupervisorErrorCode.CREDENTIAL_NOT_FOUND,
            "CREDENTIAL_INVALID": SupervisorErrorCode.LAUNCH_CONFIGURATION_INVALID,
            "INVALID_CORE_URL": SupervisorErrorCode.LAUNCH_CONFIGURATION_INVALID,
            "INVALID_WORKER_ID": SupervisorErrorCode.LAUNCH_CONFIGURATION_INVALID,
        }
        return SupervisorError(
            code=code_map.get(error.code.value, SupervisorErrorCode.LAUNCH_CONFIGURATION_INVALID),
            message="worker launch configuration could not be built",
        )

    def _build_status(self) -> SupervisorStatus:
        process = SupervisorProcessInfo(
            pid=self._state.pid,
            started_at=_iso(self._state.started_at),
            last_exit_at=_iso(self._state.last_exit_at),
            last_exit_code=self._state.last_exit_code,
            agent_version=self._state.agent_version,
            redacted_command_summary=list(self._state.redacted_command_summary),
        )
        return SupervisorStatus(
            state=self._state.state,
            selected_profile_id=self._state.selected_profile_id,
            worker_id=self._state.worker_id,
            process=process,
            restart_count=self._state.restart_count,
            next_restart_at=_iso(self._state.next_restart_at),
            last_error_code=self._state.last_error_code,
            restarts_enabled=self._state.restarts_enabled,
            recent_events=list(self._events),
            recent_logs=list(self._logs),
        )

    def _result(self, detail: str, *, ok: bool) -> SupervisorCommandResult:
        return SupervisorCommandResult(
            ok=ok,
            state=self._state.state,
            detail=detail,
            status=self._build_status(),
        )

    def _record_event(self, event_type: str, detail: str) -> None:
        event = SupervisorEvent(
            event_type=event_type,
            observed_at=self._clock().astimezone(UTC).isoformat(),
            state=self._state.state,
            detail=detail,
        )
        self._events.append(event.model_dump_json())

    async def _notify_state_change(self) -> None:
        async with self._state_changed:
            self._state_changed.notify_all()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat()
