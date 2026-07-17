from __future__ import annotations

import os
import plistlib
import stat
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol, cast

from personal_ai_os.worker_agent.launch_agent.errors import (
    LaunchAgentError,
    LaunchAgentErrorCode,
)
from personal_ai_os.worker_agent.launch_agent.launchctl import (
    LaunchctlAdapter,
    SubprocessLaunchctlAdapter,
)
from personal_ai_os.worker_agent.launch_agent.models import (
    LaunchAgentConfiguration,
    LaunchAgentOperationResult,
    LaunchAgentRuntimeState,
    LaunchAgentStatus,
    LaunchAgentValidationResult,
    LaunchctlResultCategory,
    LaunchctlServiceState,
)
from personal_ai_os.worker_agent.profiles import WorkerProfileError, WorkerProfileManager
from personal_ai_os.worker_agent.profiles.models import WorkerProfileId
from personal_ai_os.worker_agent.supervisor import (
    IpcCommand,
    IpcRequest,
    IpcResponse,
    SupervisorError,
    UnixSocketSupervisorClient,
)

_SCHEMA_VERSION = 1
_LABEL = "com.personal-ai-os.worker-agent"


class SupervisorIpcClientProtocol(Protocol):
    async def send(self, request: IpcRequest) -> IpcResponse: ...


class WorkerAgentLaunchAgentManager:
    def __init__(
        self,
        *,
        profile_manager: WorkerProfileManager,
        launchctl_adapter: LaunchctlAdapter | None = None,
        platform_system: Callable[[], str] | None = None,
        uid_provider: Callable[[], int] | None = None,
        home_directory: Path | None = None,
        runtime_directory: Path | None = None,
        working_directory: Path | None = None,
        interpreter_path: Path | None = None,
        ipc_client_factory: Callable[[Path], SupervisorIpcClientProtocol] | None = None,
        sleep: Callable[[float], None] | None = None,
        monotonic: Callable[[], float] | None = None,
        state_poll_interval_seconds: float = 0.1,
        start_timeout_seconds: float = 5.0,
        stop_timeout_seconds: float = 5.0,
    ) -> None:
        self._profile_manager = profile_manager
        self._launchctl = launchctl_adapter or SubprocessLaunchctlAdapter()
        self._platform_system = platform_system or _default_platform_system
        self._uid_provider = uid_provider or _default_uid_provider
        self._home_directory = (home_directory or Path.home()).expanduser()
        self._runtime_directory = (
            runtime_directory or self._home_directory / ".local/state/personal-ai-os"
        ).expanduser()
        self._working_directory = (
            working_directory or Path(__file__).resolve().parents[4]
        ).expanduser()
        resolved_interpreter_path = (
            interpreter_path
            if interpreter_path is not None
            else _preferred_interpreter_path(Path(sys.executable))
        )
        self._interpreter_path = resolved_interpreter_path.expanduser()
        self._ipc_client_factory = ipc_client_factory or (
            lambda path: UnixSocketSupervisorClient(
                socket_path=path,
                response_limit_bytes=65536,
            )
        )
        self._sleep = sleep or time.sleep
        self._monotonic = monotonic or time.monotonic
        self._state_poll_interval_seconds = state_poll_interval_seconds
        self._start_timeout_seconds = start_timeout_seconds
        self._stop_timeout_seconds = stop_timeout_seconds

    def generate_configuration(
        self,
        *,
        profile_id: str,
        launch_at_login: bool = False,
    ) -> LaunchAgentConfiguration:
        self._ensure_supported_platform()
        self._validate_profile(profile_id)
        interpreter = self._validate_interpreter_path(self._interpreter_path)
        working_directory = self._validate_working_directory(self._working_directory)
        launch_agents_directory = self._home_directory / "Library/LaunchAgents"
        plist_path = launch_agents_directory / f"{_LABEL}.plist"
        self._validate_owned_target_path(plist_path, launch_agents_directory)
        runtime_directory = self._runtime_directory.resolve(strict=False)
        socket_path = runtime_directory / "worker-supervisor.sock"
        lock_path = runtime_directory / "worker-supervisor.lock"
        stdout_log_path = runtime_directory / "logs/worker-agent-supervisor.stdout.log"
        stderr_log_path = runtime_directory / "logs/worker-agent-supervisor.stderr.log"
        environment_variables = self._build_launch_agent_environment(
            interpreter=interpreter,
            working_directory=working_directory,
        )
        program_arguments = [
            str(interpreter),
            "-m",
            "apps.worker_agent_supervisor.main",
            "--runtime-dir",
            str(runtime_directory),
            "run",
            "--profile",
            profile_id,
        ]
        return LaunchAgentConfiguration(
            label=_LABEL,
            plist_path=str(plist_path),
            profile_id=profile_id,
            working_directory=str(working_directory),
            stdout_log_path=str(stdout_log_path),
            stderr_log_path=str(stderr_log_path),
            runtime_directory=str(runtime_directory),
            socket_path=str(socket_path),
            lock_path=str(lock_path),
            program_arguments=program_arguments,
            environment_variables=environment_variables,
            graceful_shutdown_timeout_seconds=15,
            launch_at_login=launch_at_login,
            keep_alive_successful_exit=False,
            throttle_interval_seconds=10,
            schema_version=_SCHEMA_VERSION,
        )

    def render_plist(self, *, profile_id: str, launch_at_login: bool = False) -> str:
        configuration = self.generate_configuration(
            profile_id=profile_id,
            launch_at_login=launch_at_login,
        )
        payload = self._plist_payload(configuration)
        return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True).decode("utf-8")

    def validate_installation(self) -> LaunchAgentValidationResult:
        try:
            configuration = self.inspect_installed_configuration()
        except LaunchAgentError as exc:
            return LaunchAgentValidationResult(ok=False, errors=[exc.message], configuration=None)
        return LaunchAgentValidationResult(ok=True, errors=[], configuration=configuration)

    def install(
        self,
        *,
        profile_id: str,
        start: bool = False,
        replace: bool = False,
        launch_at_login: bool = False,
    ) -> LaunchAgentOperationResult:
        configuration = self.generate_configuration(
            profile_id=profile_id,
            launch_at_login=launch_at_login,
        )
        existing = self._read_existing_configuration_if_present(configuration)
        if existing is not None and existing != configuration and not replace:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.LAUNCH_AGENT_CONFIGURATION_CONFLICT,
                message="installed LaunchAgent configuration differs from requested configuration",
            )
        self._ensure_runtime_directories(configuration)
        self._atomic_write_plist(configuration)
        if start:
            self.start()
        return LaunchAgentOperationResult(
            ok=True,
            detail="LaunchAgent installed.",
            status=self.get_status(),
        )

    def uninstall(self) -> LaunchAgentOperationResult:
        self._ensure_supported_platform()
        status = self.get_status()
        plist_path = self._home_directory / "Library/LaunchAgents" / f"{_LABEL}.plist"
        if not plist_path.exists():
            return LaunchAgentOperationResult(ok=True, detail="LaunchAgent absent.", status=status)
        try:
            self.stop()
        except LaunchAgentError:
            pass
        self._validate_owned_target_path(plist_path, plist_path.parent)
        plist_path.unlink(missing_ok=True)
        return LaunchAgentOperationResult(
            ok=True,
            detail="LaunchAgent uninstalled.",
            status=self.get_status(),
        )

    def load(self, *, profile_id: str | None = None) -> LaunchAgentOperationResult:
        configuration = self._require_installed_configuration(profile_id=profile_id)
        self._bootstrap_launch_agent(configuration)
        self._wait_until_launchd_loaded(configuration)
        return LaunchAgentOperationResult(
            ok=True,
            detail="LaunchAgent loaded.",
            status=self.get_status(),
        )

    def unload(self, *, profile_id: str | None = None) -> LaunchAgentOperationResult:
        configuration = self._require_installed_configuration(profile_id=profile_id)
        self._bootout_launch_agent(configuration)
        self._wait_until_launchd_unloaded(configuration)
        self._wait_until_ipc_gone(configuration)
        return LaunchAgentOperationResult(
            ok=True,
            detail="LaunchAgent unloaded.",
            status=self.get_status(),
        )

    def start(self, *, profile_id: str | None = None) -> LaunchAgentOperationResult:
        configuration = self._require_installed_configuration(profile_id=profile_id)
        status = self.get_status()
        if status.runtime_state is LaunchAgentRuntimeState.RUNNING:
            return LaunchAgentOperationResult(
                ok=True,
                detail="LaunchAgent already running.",
                status=status,
            )
        if status.runtime_state is LaunchAgentRuntimeState.NOT_INSTALLED:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.LAUNCH_AGENT_NOT_INSTALLED,
                message="LaunchAgent is not installed",
            )
        if not status.loaded:
            self._bootstrap_launch_agent(configuration)
            self._wait_until_launchd_loaded(configuration)
        loaded_state = self._launchctl.print_service(
            domain=self._launchctl_domain(),
            label=configuration.label,
        )
        if loaded_state.pid is None:
            kickstart_result = self._launchctl.kickstart(
                domain=self._launchctl_domain(),
                label=configuration.label,
            )
            if not kickstart_result.ok:
                loaded_state = self._launchctl.print_service(
                    domain=self._launchctl_domain(),
                    label=configuration.label,
                )
                if loaded_state.pid is None:
                    self._recover_launch_agent(configuration)
        elif status.runtime_state is LaunchAgentRuntimeState.DEGRADED:
            self._recover_launch_agent(configuration)
        running_status = self._wait_until_supervisor_running(configuration)
        return LaunchAgentOperationResult(
            ok=True,
            detail="LaunchAgent started.",
            status=running_status,
        )

    def stop(self, *, profile_id: str | None = None) -> LaunchAgentOperationResult:
        configuration = self._require_installed_configuration(profile_id=profile_id)
        ipc_error: LaunchAgentError | None = None
        try:
            self._send_ipc(configuration.socket_path, IpcCommand.SHUTDOWN)
        except LaunchAgentError as exc:
            ipc_error = exc
        self._wait_until_ipc_gone(configuration, raise_on_timeout=False)
        self._bootout_launch_agent(configuration)
        self._wait_until_launchd_unloaded(configuration)
        self._wait_until_ipc_gone(configuration)
        detail = (
            "LaunchAgent stopped."
            if ipc_error is None
            else "LaunchAgent stopped via launchctl fallback."
        )
        return LaunchAgentOperationResult(ok=True, detail=detail, status=self.get_status())

    def restart(self, *, profile_id: str | None = None) -> LaunchAgentOperationResult:
        configuration = self._require_installed_configuration(profile_id=profile_id)
        self.stop(profile_id=configuration.profile_id)
        self.start(profile_id=configuration.profile_id)
        return LaunchAgentOperationResult(
            ok=True,
            detail="LaunchAgent restarted.",
            status=self.get_status(),
        )

    def repair(
        self,
        *,
        profile_id: str,
        start: bool = False,
        launch_at_login: bool = False,
    ) -> LaunchAgentOperationResult:
        return self.install(
            profile_id=profile_id,
            start=start,
            replace=True,
            launch_at_login=launch_at_login,
        )

    def inspect_installed_configuration(self) -> LaunchAgentConfiguration:
        self._ensure_supported_platform()
        plist_path = self._home_directory / "Library/LaunchAgents" / f"{_LABEL}.plist"
        self._validate_owned_target_path(plist_path, plist_path.parent)
        if not plist_path.exists():
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.LAUNCH_AGENT_NOT_INSTALLED,
                message="LaunchAgent is not installed",
            )
        parsed = plistlib.loads(plist_path.read_bytes())
        try:
            profile_id = str(parsed["ProgramArguments"][-1])
            socket_path = str(self._runtime_directory / "worker-supervisor.sock")
            lock_path = str(self._runtime_directory / "worker-supervisor.lock")
            return LaunchAgentConfiguration(
                label=str(parsed["Label"]),
                plist_path=str(plist_path),
                profile_id=profile_id,
                working_directory=str(parsed["WorkingDirectory"]),
                stdout_log_path=str(parsed["StandardOutPath"]),
                stderr_log_path=str(parsed["StandardErrorPath"]),
                runtime_directory=str(self._runtime_directory),
                socket_path=socket_path,
                lock_path=lock_path,
                program_arguments=[str(item) for item in parsed["ProgramArguments"]],
                environment_variables={
                    str(key): str(value)
                    for key, value in parsed.get("EnvironmentVariables", {}).items()
                },
                graceful_shutdown_timeout_seconds=15,
                launch_at_login=bool(parsed.get("RunAtLoad", False)),
                keep_alive_successful_exit=bool(
                    parsed.get("KeepAlive", {}).get("SuccessfulExit", False)
                ),
                throttle_interval_seconds=int(parsed.get("ThrottleInterval", 0)),
                schema_version=int(parsed.get("LaunchAgentSchemaVersion", 1)),
            )
        except Exception as exc:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.LAUNCH_AGENT_INVALID_CONFIGURATION,
                message="installed LaunchAgent plist is invalid",
            ) from exc

    def get_status(self) -> LaunchAgentStatus:
        self._ensure_supported_platform()
        plist_path = self._home_directory / "Library/LaunchAgents" / f"{_LABEL}.plist"
        if not plist_path.exists():
            return LaunchAgentStatus(
                runtime_state=LaunchAgentRuntimeState.NOT_INSTALLED,
                label=_LABEL,
                plist_present=False,
                loaded=False,
            )
        try:
            configuration = self.inspect_installed_configuration()
        except LaunchAgentError as exc:
            return LaunchAgentStatus(
                runtime_state=LaunchAgentRuntimeState.INVALID_CONFIGURATION,
                label=_LABEL,
                plist_present=True,
                loaded=False,
                last_validation_errors=[exc.message],
            )
        loaded_state = self._launchctl.print_service(
            domain=self._launchctl_domain(),
            label=configuration.label,
        )
        validation_errors = self._validate_profile_presence(configuration.profile_id)
        runtime_state = self._runtime_state_for(configuration, loaded_state, validation_errors)
        return LaunchAgentStatus(
            runtime_state=runtime_state,
            label=configuration.label,
            plist_present=True,
            loaded=loaded_state.loaded,
            supervisor_pid=loaded_state.pid,
            selected_profile_id=configuration.profile_id,
            config_version=configuration.schema_version,
            last_validation_errors=validation_errors,
        )

    def _runtime_state_for(
        self,
        configuration: LaunchAgentConfiguration,
        loaded_state: LaunchctlServiceState,
        validation_errors: list[str],
    ) -> LaunchAgentRuntimeState:
        if validation_errors:
            return LaunchAgentRuntimeState.DEGRADED
        if not loaded_state.loaded:
            return LaunchAgentRuntimeState.INSTALLED_NOT_LOADED
        if loaded_state.pid is None:
            return LaunchAgentRuntimeState.LOADED_STOPPED
        try:
            self._send_ipc(configuration.socket_path, IpcCommand.STATUS)
        except LaunchAgentError:
            return LaunchAgentRuntimeState.DEGRADED
        return LaunchAgentRuntimeState.RUNNING

    def _send_ipc(self, socket_path: str, command: IpcCommand) -> IpcResponse:
        client = self._ipc_client_factory(Path(socket_path))
        try:
            return _run_async(client.send(IpcRequest(schema_version=1, command=command)))
        except SupervisorError as exc:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.SUPERVISOR_IPC_UNAVAILABLE,
                message=f"supervisor IPC is unavailable ({exc.code.value.lower()})",
            ) from exc
        except Exception as exc:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.SUPERVISOR_IPC_UNAVAILABLE,
                message="supervisor IPC is unavailable",
            ) from exc

    def _bootstrap_launch_agent(self, configuration: LaunchAgentConfiguration) -> None:
        result = self._launchctl.bootstrap(
            domain=self._launchctl_domain(),
            plist_path=configuration.plist_path,
        )
        if result.ok or result.category is LaunchctlResultCategory.ALREADY_LOADED:
            return
        raise LaunchAgentError(
            code=LaunchAgentErrorCode.LAUNCH_AGENT_LOAD_FAILED,
            message="launchctl bootstrap failed",
        )

    def _bootout_launch_agent(self, configuration: LaunchAgentConfiguration) -> None:
        result = self._launchctl.bootout(
            domain=self._launchctl_domain(),
            plist_path=configuration.plist_path,
        )
        if result.ok or result.category in {
            LaunchctlResultCategory.NOT_LOADED,
            LaunchctlResultCategory.SERVICE_NOT_FOUND,
        }:
            return
        raise LaunchAgentError(
            code=LaunchAgentErrorCode.LAUNCH_AGENT_UNLOAD_FAILED,
            message="launchctl bootout failed after IPC coordination",
        )

    def _recover_launch_agent(self, configuration: LaunchAgentConfiguration) -> None:
        self._bootout_launch_agent(configuration)
        self._wait_until_launchd_unloaded(configuration)
        self._wait_until_ipc_gone(configuration)
        self._bootstrap_launch_agent(configuration)
        self._wait_until_launchd_loaded(configuration)
        result = self._launchctl.kickstart(
            domain=self._launchctl_domain(),
            label=configuration.label,
        )
        if not result.ok:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.LAUNCH_AGENT_START_FAILED,
                message="launchctl kickstart failed",
            )

    def _wait_until_launchd_loaded(self, configuration: LaunchAgentConfiguration) -> None:
        self._wait_for(
            predicate=lambda: (
                self._launchctl.print_service(
                    domain=self._launchctl_domain(),
                    label=configuration.label,
                ).loaded
            ),
            timeout_seconds=self._start_timeout_seconds,
            error_code=LaunchAgentErrorCode.LAUNCH_AGENT_TIMEOUT,
            message="LaunchAgent did not reach loaded state in time",
        )

    def _wait_until_launchd_unloaded(self, configuration: LaunchAgentConfiguration) -> None:
        self._wait_for(
            predicate=lambda: (
                not self._launchctl.print_service(
                    domain=self._launchctl_domain(),
                    label=configuration.label,
                ).loaded
            ),
            timeout_seconds=self._effective_stop_timeout(configuration),
            error_code=LaunchAgentErrorCode.LAUNCH_AGENT_TIMEOUT,
            message="LaunchAgent did not unload in time",
        )

    def _wait_until_supervisor_running(
        self,
        configuration: LaunchAgentConfiguration,
    ) -> LaunchAgentStatus:
        result: LaunchAgentStatus | None = None

        def _predicate() -> bool:
            nonlocal result
            status = self.get_status()
            result = status
            return status.runtime_state is LaunchAgentRuntimeState.RUNNING

        self._wait_for(
            predicate=_predicate,
            timeout_seconds=self._start_timeout_seconds,
            error_code=LaunchAgentErrorCode.LAUNCH_AGENT_TIMEOUT,
            message="LaunchAgent did not become ready in time",
        )
        return cast(LaunchAgentStatus, result)

    def _wait_until_ipc_gone(
        self,
        configuration: LaunchAgentConfiguration,
        *,
        raise_on_timeout: bool = True,
    ) -> None:
        socket_path = Path(configuration.socket_path)

        def _predicate() -> bool:
            if not socket_path.exists():
                return True
            try:
                self._send_ipc(configuration.socket_path, IpcCommand.STATUS)
            except LaunchAgentError:
                return not socket_path.exists()
            return False

        try:
            self._wait_for(
                predicate=_predicate,
                timeout_seconds=self._effective_stop_timeout(configuration),
                error_code=LaunchAgentErrorCode.LAUNCH_AGENT_TIMEOUT,
                message="supervisor IPC did not disappear in time",
            )
        except LaunchAgentError:
            if raise_on_timeout:
                raise

    def _effective_stop_timeout(self, configuration: LaunchAgentConfiguration) -> float:
        return max(
            self._stop_timeout_seconds,
            float(configuration.graceful_shutdown_timeout_seconds + 5),
        )

    def _wait_for(
        self,
        *,
        predicate: Callable[[], bool],
        timeout_seconds: float,
        error_code: LaunchAgentErrorCode,
        message: str,
    ) -> None:
        deadline = self._monotonic() + timeout_seconds
        while True:
            if predicate():
                return
            if self._monotonic() >= deadline:
                raise LaunchAgentError(code=error_code, message=message)
            self._sleep(self._state_poll_interval_seconds)

    def _read_existing_configuration_if_present(
        self,
        configuration: LaunchAgentConfiguration,
    ) -> LaunchAgentConfiguration | None:
        plist_path = Path(configuration.plist_path)
        if not plist_path.exists():
            return None
        return self.inspect_installed_configuration()

    def _atomic_write_plist(self, configuration: LaunchAgentConfiguration) -> None:
        plist_path = Path(configuration.plist_path)
        payload = plistlib.dumps(
            self._plist_payload(configuration),
            fmt=plistlib.FMT_XML,
            sort_keys=True,
        )
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="wb",
            dir=str(plist_path.parent),
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
        temp_path.chmod(0o600)
        temp_path.replace(plist_path)
        plist_path.chmod(0o600)

    def _plist_payload(self, configuration: LaunchAgentConfiguration) -> dict[str, object]:
        return {
            "Label": configuration.label,
            "ProgramArguments": configuration.program_arguments,
            "EnvironmentVariables": configuration.environment_variables,
            "WorkingDirectory": configuration.working_directory,
            "RunAtLoad": configuration.launch_at_login,
            "KeepAlive": {"SuccessfulExit": configuration.keep_alive_successful_exit},
            "ProcessType": "Interactive",
            "StandardOutPath": configuration.stdout_log_path,
            "StandardErrorPath": configuration.stderr_log_path,
            "ThrottleInterval": configuration.throttle_interval_seconds,
            "LaunchAgentSchemaVersion": configuration.schema_version,
        }

    def _ensure_runtime_directories(self, configuration: LaunchAgentConfiguration) -> None:
        Path(configuration.runtime_directory).mkdir(parents=True, exist_ok=True)
        Path(configuration.stdout_log_path).parent.mkdir(parents=True, exist_ok=True)
        Path(configuration.stderr_log_path).parent.mkdir(parents=True, exist_ok=True)
        Path(configuration.runtime_directory).chmod(0o700)
        Path(configuration.stdout_log_path).parent.chmod(0o700)

    def _require_installed_configuration(
        self,
        *,
        profile_id: str | None = None,
    ) -> LaunchAgentConfiguration:
        configuration = self.inspect_installed_configuration()
        if profile_id is not None and configuration.profile_id != profile_id:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.LAUNCH_AGENT_CONFIGURATION_CONFLICT,
                message="installed LaunchAgent is pinned to a different profile",
            )
        return configuration

    def _validate_profile(self, profile_id: str) -> None:
        if not profile_id.strip():
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.INVALID_PROFILE_ID,
                message="profile ID must not be empty",
            )
        try:
            self._profile_manager.get_profile_summary(WorkerProfileId(profile_id))
        except WorkerProfileError as exc:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.PROFILE_NOT_FOUND,
                message="worker profile was not found",
            ) from exc

    def _validate_profile_presence(self, profile_id: str) -> list[str]:
        try:
            self._profile_manager.get_profile_summary(WorkerProfileId(profile_id))
        except WorkerProfileError:
            return ["worker profile is missing"]
        return []

    def _validate_interpreter_path(self, interpreter_path: Path) -> Path:
        candidate = interpreter_path.expanduser()
        if not candidate.exists():
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.INTERPRETER_NOT_FOUND,
                message="Python interpreter was not found",
            )
        if not candidate.is_file():
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.INTERPRETER_NOT_FOUND,
                message="Python interpreter was not found",
            )
        if not candidate.stat().st_mode & stat.S_IXUSR:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.INTERPRETER_NOT_EXECUTABLE,
                message="Python interpreter is not executable",
            )
        return candidate.absolute()

    def _build_launch_agent_environment(
        self,
        *,
        interpreter: Path,
        working_directory: Path,
    ) -> dict[str, str]:
        parent_path = os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        environment = {
            "PYTHONPATH": str((working_directory / "src").resolve(strict=False)),
        }
        virtual_env = _virtual_env_path_for_interpreter(interpreter)
        if virtual_env is not None:
            environment["VIRTUAL_ENV"] = str(virtual_env)
            environment["PATH"] = f"{virtual_env / 'bin'}:{parent_path}"
        else:
            environment["PATH"] = parent_path
        return environment

    def _validate_working_directory(self, working_directory: Path) -> Path:
        try:
            resolved = working_directory.resolve(strict=True)
        except FileNotFoundError as exc:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.INVALID_WORKING_DIRECTORY,
                message="working directory is invalid",
            ) from exc
        if not resolved.is_dir():
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.INVALID_WORKING_DIRECTORY,
                message="working directory is invalid",
            )
        return resolved

    def _validate_owned_target_path(self, path: Path, expected_parent: Path) -> None:
        expanded_parent = expected_parent.expanduser().resolve(strict=False)
        if path.exists() and path.is_symlink():
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.SYMLINK_REJECTED,
                message="symlinked LaunchAgent paths are rejected",
            )
        if path.parent.exists() and path.parent.is_symlink():
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.SYMLINK_REJECTED,
                message="symlinked LaunchAgent directories are rejected",
            )
        if path.parent.resolve(strict=False) != expanded_parent:
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.UNSAFE_PLIST_PATH,
                message="LaunchAgent plist path is outside the expected directory",
            )

    def _ensure_supported_platform(self) -> None:
        if self._platform_system().lower() != "darwin":
            raise LaunchAgentError(
                code=LaunchAgentErrorCode.UNSUPPORTED_PLATFORM,
                message="LaunchAgent management is only supported on macOS",
            )

    def _launchctl_domain(self) -> str:
        return f"gui/{self._uid_provider()}"


def _default_platform_system() -> str:
    import platform

    return platform.system()


def _preferred_interpreter_path(interpreter_path: Path) -> Path:
    virtual_env = os.environ.get("VIRTUAL_ENV")
    if virtual_env:
        virtual_env_path = Path(virtual_env).expanduser().resolve(strict=False)
        for executable_name in ("python3", "python"):
            candidate = virtual_env_path / "bin" / executable_name
            if candidate.exists():
                return candidate
    return interpreter_path


def _virtual_env_path_for_interpreter(interpreter: Path) -> Path | None:
    bin_directory = interpreter.parent
    if bin_directory.name != "bin":
        return None
    virtual_env = bin_directory.parent
    if (virtual_env / "pyvenv.cfg").exists():
        return virtual_env
    return None


def _default_uid_provider() -> int:
    import os

    return os.getuid()


def _run_async(awaitable: Awaitable[IpcResponse] | IpcResponse) -> IpcResponse:
    import asyncio

    if not asyncio.iscoroutine(awaitable):
        return cast(IpcResponse, awaitable)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(cast(Coroutine[object, object, IpcResponse], awaitable))
    raise RuntimeError("cannot use synchronous IPC helper while event loop is already running")
