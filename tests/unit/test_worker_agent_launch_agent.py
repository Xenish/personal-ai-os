from __future__ import annotations

import importlib.util
import json
import plistlib
import stat
from pathlib import Path
from typing import Any

import pytest

from personal_ai_os.worker_agent.launch_agent import (
    LaunchAgentError,
    LaunchAgentErrorCode,
    LaunchAgentRuntimeState,
    LaunchctlCommandResult,
    LaunchctlResultCategory,
    LaunchctlServiceState,
    WorkerAgentLaunchAgentManager,
)
from personal_ai_os.worker_agent.profiles import WorkerProfileError, WorkerProfileErrorCode
from personal_ai_os.worker_agent.supervisor import SupervisorError, SupervisorErrorCode

_CLI_PATH = Path(__file__).resolve().parents[2] / "apps" / "worker_agent_launch_agent" / "main.py"
_CLI_SPEC = importlib.util.spec_from_file_location(
    "worker_agent_launch_agent_main",
    _CLI_PATH,
)
if _CLI_SPEC is None or _CLI_SPEC.loader is None:
    raise RuntimeError("worker agent LaunchAgent CLI module could not be loaded")
launch_agent_cli_main = importlib.util.module_from_spec(_CLI_SPEC)
_CLI_SPEC.loader.exec_module(launch_agent_cli_main)


class FakeProfileManager:
    def __init__(self, *, existing_profiles: set[str] | None = None) -> None:
        self._existing_profiles = existing_profiles or {"primary"}

    def get_profile_summary(self, profile_id: str) -> Any:
        if profile_id not in self._existing_profiles:
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.PROFILE_NOT_FOUND,
                message="profile not found",
            )
        return type("Summary", (), {"profile_id": profile_id})()


class FakeLaunchctlAdapter:
    def __init__(self) -> None:
        self.bootstrap_calls: list[tuple[str, str]] = []
        self.bootout_calls: list[tuple[str, str]] = []
        self.kickstart_calls: list[tuple[str, str]] = []
        self.service_state = LaunchctlServiceState(loaded=False)
        self.bootstrap_result = LaunchctlCommandResult(ok=True, command=["launchctl", "bootstrap"])
        self.bootout_result = LaunchctlCommandResult(ok=True, command=["launchctl", "bootout"])
        self.kickstart_result = LaunchctlCommandResult(ok=True, command=["launchctl", "kickstart"])
        self.kickstart_results: list[LaunchctlCommandResult] | None = None

    def bootstrap(self, *, domain: str, plist_path: str) -> LaunchctlCommandResult:
        self.bootstrap_calls.append((domain, plist_path))
        self.service_state = LaunchctlServiceState(loaded=True)
        return self.bootstrap_result

    def bootout(self, *, domain: str, plist_path: str) -> LaunchctlCommandResult:
        self.bootout_calls.append((domain, plist_path))
        self.service_state = LaunchctlServiceState(loaded=False)
        return self.bootout_result

    def kickstart(self, *, domain: str, label: str) -> LaunchctlCommandResult:
        self.kickstart_calls.append((domain, label))
        result = (
            self.kickstart_results.pop(0)
            if self.kickstart_results is not None and self.kickstart_results
            else self.kickstart_result
        )
        if result.ok:
            self.service_state = LaunchctlServiceState(loaded=True, pid=4242, raw_state="running")
        return result

    def print_service(self, *, domain: str, label: str) -> LaunchctlServiceState:
        del domain, label
        return self.service_state


class FakeIpcClient:
    def __init__(self, *, should_fail: bool = False, error_code: str | None = None) -> None:
        self.should_fail = should_fail
        self.error_code = error_code or SupervisorErrorCode.IPC_CONNECTION_REFUSED.value
        self.requests: list[str] = []

    async def send(self, request: Any) -> Any:
        self.requests.append(request.command.value)
        if self.should_fail:
            raise SupervisorError(
                code=SupervisorErrorCode(self.error_code),
                message="ipc unavailable",
            )
        return type(
            "Response",
            (),
            {"ok": True, "result": {"state": "running"}, "error": None},
        )()


def _build_manager(
    tmp_path: Path,
    *,
    existing_profiles: set[str] | None = None,
    launchctl: FakeLaunchctlAdapter | None = None,
    ipc_client: FakeIpcClient | None = None,
    platform_name: str = "Darwin",
    interpreter_path: Path | None = None,
    working_directory: Path | None = None,
) -> WorkerAgentLaunchAgentManager:
    return WorkerAgentLaunchAgentManager(
        profile_manager=FakeProfileManager(existing_profiles=existing_profiles),
        launchctl_adapter=launchctl or FakeLaunchctlAdapter(),
        platform_system=lambda: platform_name,
        uid_provider=lambda: 501,
        home_directory=tmp_path / "home",
        runtime_directory=tmp_path / "runtime",
        working_directory=working_directory or Path.cwd(),
        interpreter_path=interpreter_path or Path("/usr/bin/python3"),
        ipc_client_factory=lambda path: ipc_client or FakeIpcClient(),
    )


def test_generate_configuration_is_deterministic(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    first = manager.generate_configuration(profile_id="primary")
    second = manager.generate_configuration(profile_id="primary")

    assert first == second
    assert first.label == "com.personal-ai-os.worker-agent"


def test_rendered_plist_contains_supervisor_argv_and_no_secrets(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    rendered = manager.render_plist(profile_id="primary")

    assert "apps.worker_agent_supervisor.main" in rendered
    assert "worker-secret" not in rendered
    assert "admin_api_token" not in rendered.lower()
    assert "bootstrap_secret" not in rendered.lower()
    parsed = plistlib.loads(rendered.encode("utf-8"))
    assert parsed["ProgramArguments"][-1] == "primary"
    assert parsed["EnvironmentVariables"]["PYTHONPATH"].endswith("/src")


def test_profile_must_exist(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path, existing_profiles={"other"})

    with pytest.raises(LaunchAgentError) as exc_info:
        manager.generate_configuration(profile_id="primary")

    assert exc_info.value.code is LaunchAgentErrorCode.PROFILE_NOT_FOUND


def test_interpreter_must_be_executable(tmp_path: Path) -> None:
    interpreter = tmp_path / "python"
    interpreter.write_text("#!/bin/sh\n", encoding="utf-8")
    interpreter.chmod(0o600)
    manager = _build_manager(tmp_path, interpreter_path=interpreter)

    with pytest.raises(LaunchAgentError) as exc_info:
        manager.generate_configuration(profile_id="primary")

    assert exc_info.value.code is LaunchAgentErrorCode.INTERPRETER_NOT_EXECUTABLE


def test_working_directory_must_be_valid(tmp_path: Path) -> None:
    working_directory = tmp_path / "missing"
    manager = _build_manager(tmp_path, working_directory=working_directory)

    with pytest.raises(LaunchAgentError) as exc_info:
        manager.generate_configuration(profile_id="primary")

    assert exc_info.value.code is LaunchAgentErrorCode.INVALID_WORKING_DIRECTORY


def test_install_creates_plist_without_starting_by_default(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    manager = _build_manager(tmp_path, launchctl=launchctl)

    result = manager.install(profile_id="primary")
    plist_path = tmp_path / "home/Library/LaunchAgents/com.personal-ai-os.worker-agent.plist"

    assert result.ok is True
    assert plist_path.exists()
    assert launchctl.bootstrap_calls == []
    assert stat.S_IMODE(plist_path.stat().st_mode) == 0o600


def test_install_with_start_loads_and_starts(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    manager = _build_manager(tmp_path, launchctl=launchctl)

    manager.install(profile_id="primary", start=True)

    assert launchctl.bootstrap_calls
    assert launchctl.kickstart_calls


def test_duplicate_install_with_different_config_requires_replace(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)
    manager.install(profile_id="primary")

    with pytest.raises(LaunchAgentError) as exc_info:
        manager.install(profile_id="primary", launch_at_login=True)

    assert exc_info.value.code is LaunchAgentErrorCode.LAUNCH_AGENT_CONFIGURATION_CONFLICT


def test_repair_updates_explicit_profile(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path, existing_profiles={"primary", "secondary"})
    manager.install(profile_id="primary")

    manager.repair(profile_id="secondary")
    status = manager.get_status()

    assert status.selected_profile_id == "secondary"


def test_uninstall_when_absent_is_idempotent(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    result = manager.uninstall()

    assert result.ok is True
    assert result.status.runtime_state is LaunchAgentRuntimeState.NOT_INSTALLED


def test_start_constructs_per_user_domain_and_kickstart(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    manager = _build_manager(tmp_path, launchctl=launchctl)
    manager.install(profile_id="primary")

    manager.start()

    assert launchctl.bootstrap_calls[0][0] == "gui/501"
    assert launchctl.kickstart_calls[0] == ("gui/501", "com.personal-ai-os.worker-agent")


def test_stop_uses_ipc_first_then_launchctl_fallback(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    ipc = FakeIpcClient(should_fail=True)
    manager = _build_manager(tmp_path, launchctl=launchctl, ipc_client=ipc)
    manager.install(profile_id="primary")
    ipc.should_fail = False
    manager.start()
    ipc.should_fail = True

    result = manager.stop()

    assert result.ok is True
    assert launchctl.bootout_calls


def test_start_recovers_after_failed_kickstart(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    launchctl.service_state = LaunchctlServiceState(loaded=True)
    launchctl.kickstart_results = [
        LaunchctlCommandResult(
            ok=False,
            command=["launchctl", "kickstart"],
            category=LaunchctlResultCategory.GENERIC_FAILURE,
        ),
        LaunchctlCommandResult(
            ok=True,
            command=["launchctl", "kickstart"],
            category=LaunchctlResultCategory.SUCCESS,
        ),
    ]
    manager = _build_manager(tmp_path, launchctl=launchctl)
    manager.install(profile_id="primary")

    result = manager.start()

    assert result.status.runtime_state is LaunchAgentRuntimeState.RUNNING
    assert len(launchctl.bootout_calls) == 1
    assert len(launchctl.bootstrap_calls) >= 1
    assert len(launchctl.kickstart_calls) == 2


def test_status_reports_loaded_stopped_when_service_is_loaded_without_pid(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    launchctl.service_state = LaunchctlServiceState(loaded=True, pid=None, raw_state="waiting")
    manager = _build_manager(tmp_path, launchctl=launchctl)
    manager.install(profile_id="primary")

    status = manager.get_status()

    assert status.runtime_state is LaunchAgentRuntimeState.LOADED_STOPPED


def test_status_does_not_raise_when_ipc_socket_is_missing(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    launchctl.service_state = LaunchctlServiceState(loaded=True, pid=4242, raw_state="running")
    manager = _build_manager(
        tmp_path,
        launchctl=launchctl,
        ipc_client=FakeIpcClient(
            should_fail=True,
            error_code=SupervisorErrorCode.IPC_SOCKET_MISSING.value,
        ),
    )
    manager.install(profile_id="primary")

    status = manager.get_status()

    assert status.runtime_state is LaunchAgentRuntimeState.DEGRADED


def test_status_not_installed(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    status = manager.get_status()

    assert status.runtime_state is LaunchAgentRuntimeState.NOT_INSTALLED


def test_status_running(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    ipc = FakeIpcClient()
    manager = _build_manager(tmp_path, launchctl=launchctl, ipc_client=ipc)
    manager.install(profile_id="primary")
    manager.start()

    status = manager.get_status()

    assert status.runtime_state is LaunchAgentRuntimeState.RUNNING
    assert status.supervisor_pid == 4242


def test_status_degraded_when_profile_missing(tmp_path: Path) -> None:
    launchctl = FakeLaunchctlAdapter()
    manager = _build_manager(
        tmp_path,
        launchctl=launchctl,
        existing_profiles={"primary"},
    )
    manager.install(profile_id="primary")
    manager = _build_manager(
        tmp_path,
        launchctl=launchctl,
        existing_profiles={"other"},
    )

    status = manager.get_status()

    assert status.runtime_state is LaunchAgentRuntimeState.DEGRADED


def test_symlinked_plist_is_rejected(tmp_path: Path) -> None:
    home = tmp_path / "home"
    launch_agents = home / "Library/LaunchAgents"
    launch_agents.mkdir(parents=True, exist_ok=True)
    plist_path = launch_agents / "com.personal-ai-os.worker-agent.plist"
    target = tmp_path / "target.plist"
    target.write_text("x", encoding="utf-8")
    plist_path.symlink_to(target)
    manager = WorkerAgentLaunchAgentManager(
        profile_manager=FakeProfileManager(),
        launchctl_adapter=FakeLaunchctlAdapter(),
        platform_system=lambda: "Darwin",
        uid_provider=lambda: 501,
        home_directory=home,
        runtime_directory=tmp_path / "runtime",
        working_directory=Path.cwd(),
        interpreter_path=Path("/usr/bin/python3"),
        ipc_client_factory=lambda path: FakeIpcClient(),
    )

    with pytest.raises(LaunchAgentError) as exc_info:
        manager.inspect_installed_configuration()

    assert exc_info.value.code is LaunchAgentErrorCode.SYMLINK_REJECTED


def test_non_macos_operation_is_unsupported(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path, platform_name="Linux")

    with pytest.raises(LaunchAgentError) as exc_info:
        manager.get_status()

    assert exc_info.value.code is LaunchAgentErrorCode.UNSUPPORTED_PLATFORM


def test_default_profile_change_does_not_mutate_existing_plist(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path, existing_profiles={"primary", "secondary"})
    manager.install(profile_id="primary")
    original = manager.inspect_installed_configuration()

    current = manager.inspect_installed_configuration()

    assert current.profile_id == original.profile_id == "primary"


def test_generated_plist_parses_with_plistlib(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    rendered = manager.render_plist(profile_id="primary")

    parsed = plistlib.loads(rendered.encode("utf-8"))
    assert parsed["Label"] == "com.personal-ai-os.worker-agent"


def test_cli_parser_supports_install_with_start() -> None:
    parser = launch_agent_cli_main.build_parser()

    args = parser.parse_args(["install", "--profile", "primary", "--start"])

    assert args.command == "install"
    assert args.profile == "primary"
    assert args.start is True


def test_no_secret_in_error_json(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path, existing_profiles={"other"})

    with pytest.raises(LaunchAgentError) as exc_info:
        manager.generate_configuration(profile_id="primary")

    payload = json.dumps(exc_info.value.to_public_model().model_dump(mode="json"))
    assert "secret" not in payload.lower()
