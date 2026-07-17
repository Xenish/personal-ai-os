from __future__ import annotations

import importlib.util
import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from personal_ai_os.worker_agent.diagnostics import (
    CLI_EXIT_BLOCKING_CHECKS,
    CLI_EXIT_INTERNAL_FAILURE,
    CLI_EXIT_OK,
    DiagnosticsConfig,
    collect_diagnostics_snapshot,
    render_snapshot_json,
)
from personal_ai_os.worker_agent.diagnostics.probes import (
    CommandExecutionResult,
    DiskUsageStats,
    HealthCheckResult,
    PlatformFacts,
    SystemCommandRunner,
)
from personal_ai_os.worker_agent.diagnostics.service import DiagnosticsDependencies

_CLI_PATH = Path(__file__).resolve().parents[2] / "apps" / "worker_agent_diagnostics" / "main.py"
_CLI_SPEC = importlib.util.spec_from_file_location("worker_agent_diagnostics_main", _CLI_PATH)
if _CLI_SPEC is None or _CLI_SPEC.loader is None:
    raise RuntimeError("worker agent diagnostics CLI module could not be loaded")
diagnostics_main = importlib.util.module_from_spec(_CLI_SPEC)
_CLI_SPEC.loader.exec_module(diagnostics_main)


FIXED_TIME = datetime(2026, 7, 17, 12, 0, tzinfo=UTC)


@dataclass
class FakeCommandRunner:
    results: dict[tuple[str, ...], CommandExecutionResult]

    def run(
        self,
        argv: list[str],
        *,
        timeout_seconds: float,
        maximum_output_bytes: int,
    ) -> CommandExecutionResult:
        del timeout_seconds, maximum_output_bytes
        key = tuple(argv)
        result = self.results.get(key)
        if result is None:
            return CommandExecutionResult(
                argv=key,
                exit_code=None,
                stdout="",
                stderr="",
                timed_out=False,
                truncated=False,
                error_message="command not found",
            )
        return result


@dataclass
class FakeNetworkClient:
    result: HealthCheckResult

    def check_health(self, base_url: str, *, timeout_seconds: float) -> HealthCheckResult:
        del base_url, timeout_seconds
        return self.result


def test_macos_arm64_is_normalized() -> None:
    snapshot = _collect_with_platform(machine="aarch64", system="Darwin")

    assert snapshot.operating_system == "macos"
    assert snapshot.architecture == "arm64"
    assert _check(snapshot, "architecture").metadata["translation_mode"] == "native"


def test_x86_64_is_normalized() -> None:
    snapshot = _collect_with_platform(machine="amd64")

    assert snapshot.architecture == "x86_64"


def test_native_apple_silicon_process_is_non_blocking() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("sysctl", "-n", "hw.optional.arm64"): _command_result(exit_code=0, stdout="1"),
            ("sysctl", "-n", "sysctl.proc_translated"): _command_result(exit_code=0, stdout="0"),
        },
        platform_facts=PlatformFacts(
            system="Darwin",
            release="24.0.0",
            version="Darwin Kernel Version RELEASE_ARM64_T8142",
            machine="arm64",
            processor="arm",
            logical_cpu_count=10,
            python_version="3.12.4",
            python_executable="/Users/tester/.venv/bin/python",
        ),
    )

    architecture_check = _check(snapshot, "architecture")
    assert architecture_check.status == "installed"
    assert architecture_check.severity == "info"
    assert "architecture" not in snapshot.blocking_check_ids


def test_apple_silicon_host_with_rosetta_process_is_warning_not_blocking() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("sysctl", "-n", "hw.optional.arm64"): _command_result(exit_code=0, stdout="1"),
            ("sysctl", "-n", "sysctl.proc_translated"): _command_result(exit_code=0, stdout="1"),
        },
        platform_facts=PlatformFacts(
            system="Darwin",
            release="24.0.0",
            version="Darwin Kernel Version RELEASE_ARM64_T8142",
            machine="x86_64",
            processor="i386",
            logical_cpu_count=10,
            python_version="3.12.4",
            python_executable="/Users/tester/.venv/bin/python",
        ),
    )

    architecture_check = _check(snapshot, "architecture")
    assert snapshot.architecture == "arm64"
    assert architecture_check.status == "installed"
    assert architecture_check.severity == "warning"
    assert architecture_check.metadata["host_architecture"] == "arm64"
    assert architecture_check.metadata["process_architecture"] == "x86_64"
    assert architecture_check.metadata["translation_mode"] == "rosetta"
    assert "arch:arm64" in snapshot.detected_capabilities
    assert "arch:x86_64" not in snapshot.detected_capabilities
    assert "architecture" not in snapshot.blocking_check_ids


def test_actual_intel_host_remains_blocking() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("sysctl", "-n", "hw.optional.arm64"): _command_result(exit_code=0, stdout="0"),
            ("sysctl", "-n", "sysctl.proc_translated"): _command_result(exit_code=0, stdout="0"),
        },
        platform_facts=PlatformFacts(
            system="Darwin",
            release="23.0.0",
            version="Darwin Kernel Version",
            machine="x86_64",
            processor="i386",
            logical_cpu_count=8,
            python_version="3.12.4",
            python_executable="/Users/tester/.venv/bin/python",
        ),
    )

    architecture_check = _check(snapshot, "architecture")
    assert architecture_check.status == "incompatible"
    assert architecture_check.severity == "blocking"
    assert "architecture" in snapshot.blocking_check_ids


def test_unknown_architecture_is_blocking() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("sysctl", "-n", "hw.optional.arm64"): _command_result(exit_code=1, stderr="failed"),
            ("sysctl", "-n", "sysctl.proc_translated"): _command_result(
                exit_code=1,
                stderr="failed",
            ),
        },
        platform_facts=PlatformFacts(
            system="Darwin",
            release="23.0.0",
            version="Darwin Kernel Version",
            machine="unknown",
            processor="unknown",
            logical_cpu_count=8,
            python_version="3.12.4",
            python_executable="/Users/tester/.venv/bin/python",
        ),
    )

    architecture_check = _check(snapshot, "architecture")
    assert architecture_check.status == "unavailable"
    assert architecture_check.severity == "blocking"


def test_sysctl_missing_uses_kernel_arm64_signal() -> None:
    snapshot = _collect_with_runner_results(
        {},
        platform_facts=PlatformFacts(
            system="Darwin",
            release="24.0.0",
            version="Darwin Kernel Version RELEASE_ARM64_T8142",
            machine="x86_64",
            processor="i386",
            logical_cpu_count=10,
            python_version="3.12.4",
            python_executable="/Users/tester/.venv/bin/python",
        ),
    )

    architecture_check = _check(snapshot, "architecture")
    assert architecture_check.metadata["host_architecture"] == "arm64"


def test_unsupported_operating_system_is_reported() -> None:
    snapshot = _collect_with_platform(system="Linux")

    check = _check(snapshot, "operating_system")
    assert check.status == "incompatible"
    assert snapshot.blocking_check_ids == ["operating_system"]


@pytest.mark.parametrize(
    ("bytes_total", "expected_class"),
    [
        (7 * 1024**3, "under_8_gb"),
        (8 * 1024**3, "8_to_15_gb"),
        (16 * 1024**3, "16_to_31_gb"),
        (32 * 1024**3, "32_to_63_gb"),
        (64 * 1024**3, "64_gb_plus"),
    ],
)
def test_memory_class_boundaries(bytes_total: int, expected_class: str) -> None:
    snapshot = _collect_with_overrides(memory_bytes=bytes_total)

    check = _check(snapshot, "memory")
    assert check.observed_value["memory_class"] == expected_class


def test_disk_threshold_is_blocking_when_below_minimum() -> None:
    snapshot = _collect_with_overrides(
        disk_usage=DiskUsageStats(total_bytes=100, free_bytes=5),
        config=DiagnosticsConfig(minimum_free_disk_bytes=10),
    )

    check = _check(snapshot, "disk")
    assert check.status == "incompatible"
    assert check.severity == "blocking"


def test_python_runtime_compatible() -> None:
    snapshot = _collect_with_platform(python_version="3.12.4")
    assert _check(snapshot, "python_runtime").status == "installed"


def test_python_runtime_incompatible() -> None:
    snapshot = _collect_with_platform(python_version="3.11.9")
    assert _check(snapshot, "python_runtime").status == "incompatible"


def test_docker_cli_missing() -> None:
    snapshot = _collect_with_runner_results({})

    assert _check(snapshot, "docker_cli").status == "missing"


def test_docker_daemon_unavailable() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "info", "--format", "{{json .ServerVersion}}"): _command_result(
                exit_code=1, stderr="cannot connect"
            ),
        }
    )

    assert _check(snapshot, "docker_daemon").status == "unavailable"


def test_docker_healthy() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "info", "--format", "{{json .ServerVersion}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
        }
    )

    assert _check(snapshot, "docker_daemon").status == "installed"
    assert "docker" in snapshot.detected_capabilities


def test_core_url_invalid_scheme() -> None:
    snapshot = _collect_with_overrides(config=DiagnosticsConfig(core_url="ftp://core.example.com"))
    assert _check(snapshot, "core_url").status == "incompatible"


def test_https_core_reachable() -> None:
    snapshot = _collect_with_overrides(
        config=DiagnosticsConfig(core_url="https://core.example.com"),
        network_result=HealthCheckResult(
            ok=True,
            checked_url="https://core.example.com/health/ready",
            status_code=200,
            error_kind=None,
            error_message=None,
        ),
    )

    assert _check(snapshot, "core_url").status == "installed"


def test_core_url_tls_failure() -> None:
    snapshot = _collect_with_overrides(
        config=DiagnosticsConfig(core_url="https://core.example.com"),
        network_result=HealthCheckResult(
            ok=False,
            checked_url="https://core.example.com/health/ready",
            status_code=None,
            error_kind="tls_error",
            error_message="certificate verify failed",
        ),
    )

    assert _check(snapshot, "core_url").status == "unavailable"


def test_local_http_rejected_without_local_development() -> None:
    snapshot = _collect_with_overrides(config=DiagnosticsConfig(core_url="http://localhost:8000"))
    assert _check(snapshot, "core_url").status == "incompatible"


def test_local_http_allowed_with_local_development() -> None:
    snapshot = _collect_with_overrides(
        config=DiagnosticsConfig(
            core_url="http://localhost:8000",
            allow_insecure_local_core=True,
        ),
        network_result=HealthCheckResult(
            ok=True,
            checked_url="http://localhost:8000/health/live",
            status_code=200,
            error_kind=None,
            error_message=None,
        ),
    )
    assert _check(snapshot, "core_url").status == "installed"


def test_tailscale_missing() -> None:
    snapshot = _collect_with_runner_results({})
    assert _check(snapshot, "tailscale").status == "optional"


def test_tailscale_disconnected() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("tailscale", "status", "--json"): _command_result(
                exit_code=0,
                stdout='{"BackendState":"Stopped"}',
            )
        }
    )
    assert (
        _check(snapshot, "tailscale").short_summary == "Tailscale is installed but not connected."
    )


def test_tailscale_connected() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("tailscale", "status", "--json"): _command_result(
                exit_code=0,
                stdout='{"BackendState":"Running","CurrentTailnet":{"Name":"example.ts.net"}}',
            )
        }
    )
    assert _check(snapshot, "tailscale").status == "installed"


def test_valid_digest_pinned_sandbox_image_present() -> None:
    image = "registry.example.com/personal-ai-os/python-safe-offline@sha256:" + ("a" * 64)
    snapshot = _collect_with_runner_results(
        {
            ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "info", "--format", "{{json .ServerVersion}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "image", "inspect", image): _command_result(exit_code=0, stdout="[]"),
        },
        config=DiagnosticsConfig(sandbox_image_reference=image),
    )

    assert _check(snapshot, "sandbox_image").status == "installed"
    assert "python_script_v1" in snapshot.detected_capabilities


def test_sandbox_image_missing() -> None:
    image = "registry.example.com/personal-ai-os/python-safe-offline@sha256:" + ("a" * 64)
    snapshot = _collect_with_runner_results(
        {
            ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "info", "--format", "{{json .ServerVersion}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "image", "inspect", image): _command_result(
                exit_code=1,
                stderr="No such image",
            ),
        },
        config=DiagnosticsConfig(sandbox_image_reference=image),
    )

    assert _check(snapshot, "sandbox_image").status == "missing"


def test_mutable_sandbox_image_reference_is_rejected() -> None:
    snapshot = _collect_with_overrides(
        config=DiagnosticsConfig(sandbox_image_reference="python:3.12")
    )
    assert _check(snapshot, "sandbox_image").status == "incompatible"


def test_metal_detection() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("system_profiler", "SPDisplaysDataType", "-json"): _command_result(
                exit_code=0,
                stdout='{"SPDisplaysDataType":[{"spdisplays_metal":"supported"}]}',
            )
        }
    )
    assert _check(snapshot, "metal").status == "installed"
    assert "metal" in snapshot.detected_capabilities


def test_optional_tool_detection() -> None:
    snapshot = _collect_with_runner_results(
        {("ffmpeg", "-version"): _command_result(exit_code=0, stdout="ffmpeg version 7.0")}
    )
    assert _check(snapshot, "optional_tool:ffmpeg").status == "installed"
    assert "tool:ffmpeg" in snapshot.detected_capabilities


def test_capability_mapping_is_deterministic() -> None:
    image = "registry.example.com/personal-ai-os/python-safe-offline@sha256:" + ("b" * 64)
    snapshot = _collect_with_runner_results(
        {
            ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "info", "--format", "{{json .ServerVersion}}"): _command_result(
                exit_code=0, stdout='"27.0.1"'
            ),
            ("docker", "image", "inspect", image): _command_result(exit_code=0, stdout="[]"),
            ("ffmpeg", "-version"): _command_result(exit_code=0, stdout="ffmpeg version 7.0"),
        },
        config=DiagnosticsConfig(sandbox_image_reference=image),
    )
    assert snapshot.detected_capabilities == sorted(snapshot.detected_capabilities)


def test_deterministic_result_ordering() -> None:
    snapshot = _collect_with_overrides()
    assert [item.check_id for item in snapshot.diagnostics] == sorted(
        item.check_id for item in snapshot.diagnostics
    )


def test_subprocess_timeout_is_reported() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
                timed_out=True
            )
        }
    )
    assert _check(snapshot, "docker_cli").status == "unavailable"


def test_metal_timeout_remains_non_blocking() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("system_profiler", "SPDisplaysDataType", "-json"): _command_result(timed_out=True),
        }
    )

    check = _check(snapshot, "metal")
    assert check.severity == "warning"
    assert "metal" not in snapshot.blocking_check_ids


def test_tailscale_timeout_remains_non_blocking() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("tailscale", "status", "--json"): _command_result(timed_out=True),
        }
    )

    check = _check(snapshot, "tailscale")
    assert check.severity == "warning"
    assert "tailscale" not in snapshot.blocking_check_ids


def test_optional_ffmpeg_timeout_remains_non_blocking() -> None:
    snapshot = _collect_with_runner_results(
        {
            ("ffmpeg", "-version"): _command_result(timed_out=True),
        }
    )

    check = _check(snapshot, "optional_tool:ffmpeg")
    assert check.severity == "warning"
    assert "optional_tool:ffmpeg" not in snapshot.blocking_check_ids


def test_bounded_subprocess_output() -> None:
    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        del args, kwargs
        return subprocess.CompletedProcess(["docker"], 0, stdout="x" * 200, stderr="")

    runner = SystemCommandRunner()
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(subprocess, "run", fake_run)
    try:
        result = runner.run(["docker", "version"], timeout_seconds=1, maximum_output_bytes=32)
    finally:
        monkeypatch.undo()
    assert len(result.stdout.encode("utf-8")) <= 32
    assert result.truncated is True


def test_secret_redaction() -> None:
    snapshot = _collect_with_overrides(
        config=DiagnosticsConfig(core_url="https://user:pass@core.example.com?token=secret"),
        network_result=HealthCheckResult(
            ok=False,
            checked_url="https://user:pass@core.example.com/health/ready?token=secret",
            status_code=None,
            error_kind="tls_error",
            error_message="certificate verify failed",
        ),
    )
    payload = render_snapshot_json(snapshot, pretty=False)
    assert "user:pass" not in payload
    assert "token=secret" not in payload


def test_home_path_redaction() -> None:
    snapshot = _collect_with_overrides(
        platform_facts=PlatformFacts(
            system="Darwin",
            release="24.0.0",
            version="Darwin Kernel Version",
            machine="arm64",
            processor="Apple M5",
            logical_cpu_count=10,
            python_version="3.12.4",
            python_executable="/Users/tester/.pyenv/versions/3.12.4/bin/python",
        )
    )
    rendered = render_snapshot_json(snapshot, pretty=False)
    assert "/Users/tester" not in rendered


def test_cli_json_output(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = _collect_with_runner_results({})
    monkeypatch.setattr(diagnostics_main, "collect_diagnostics_snapshot", lambda config: snapshot)
    monkeypatch.setattr(
        diagnostics_main,
        "render_snapshot_json",
        lambda snap, pretty: render_snapshot_json(snap, pretty=pretty),
    )
    monkeypatch.setattr("sys.argv", ["worker-agent-diagnostics", "--pretty"])

    with pytest.raises(SystemExit) as exc_info:
        diagnostics_main.main()

    assert exc_info.value.code == CLI_EXIT_BLOCKING_CHECKS
    output = capsys.readouterr().out
    assert json.loads(output)["schema_version"] == 1


def test_cli_exit_code_ok(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox_image_reference = "registry.example.com/personal-ai-os/python-safe-offline@sha256:" + (
        "c" * 64
    )
    snapshot = _collect_with_runner_results(
        {
            ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
                exit_code=0,
                stdout='"27.0.1"',
            ),
            ("docker", "info", "--format", "{{json .ServerVersion}}"): _command_result(
                exit_code=0,
                stdout='"27.0.1"',
            ),
            ("system_profiler", "SPDisplaysDataType", "-json"): _command_result(
                exit_code=0,
                stdout='{"SPDisplaysDataType":[{"spdisplays_metal":"supported"}]}',
            ),
            ("docker", "image", "inspect", sandbox_image_reference): _command_result(
                exit_code=0,
                stdout="[]",
            ),
        },
        config=DiagnosticsConfig(
            core_url="https://core.example.com",
            sandbox_image_reference=sandbox_image_reference,
        ),
        network_result=HealthCheckResult(
            ok=True,
            checked_url="https://core.example.com/health/ready",
            status_code=200,
            error_kind=None,
            error_message=None,
        ),
    )
    monkeypatch.setattr(diagnostics_main, "collect_diagnostics_snapshot", lambda config: snapshot)
    monkeypatch.setattr(
        diagnostics_main,
        "render_snapshot_json",
        lambda snap, pretty: render_snapshot_json(snap, pretty=pretty),
    )
    monkeypatch.setattr("sys.argv", ["worker-agent-diagnostics"])

    with pytest.raises(SystemExit) as exc_info:
        diagnostics_main.main()

    assert exc_info.value.code == CLI_EXIT_OK
    assert capsys.readouterr().out


def test_cli_internal_failure_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def raise_failure(config: DiagnosticsConfig) -> Any:
        del config
        raise RuntimeError("boom")

    monkeypatch.setattr(diagnostics_main, "collect_diagnostics_snapshot", raise_failure)
    monkeypatch.setattr("sys.argv", ["worker-agent-diagnostics"])

    with pytest.raises(SystemExit) as exc_info:
        diagnostics_main.main()

    assert exc_info.value.code == CLI_EXIT_INTERNAL_FAILURE
    assert "internal_diagnostic_failure" in capsys.readouterr().out


def test_cli_output_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = _collect_with_overrides()
    output_path = tmp_path / "diagnostics.json"
    monkeypatch.setattr(diagnostics_main, "collect_diagnostics_snapshot", lambda config: snapshot)
    monkeypatch.setattr(
        diagnostics_main,
        "render_snapshot_json",
        lambda snap, pretty: render_snapshot_json(snap, pretty=pretty),
    )
    monkeypatch.setattr("sys.argv", ["worker-agent-diagnostics", "--output", str(output_path)])

    with pytest.raises(SystemExit):
        diagnostics_main.main()

    assert output_path.exists()


def test_runner_never_uses_shell_and_never_requests_privileged_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[list[str], bool]] = []

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        argv = list(args[0])
        seen.append((argv, bool(kwargs["shell"])))
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    runner = SystemCommandRunner()
    runner.run(["docker", "version"], timeout_seconds=1, maximum_output_bytes=128)
    argv, used_shell = seen[0]
    assert used_shell is False
    assert argv[0] not in {"sudo", "brew", "apt", "pip"}


def _collect_with_platform(
    *,
    system: str = "Darwin",
    machine: str = "arm64",
    python_version: str = "3.12.4",
) -> Any:
    return _collect_with_overrides(
        platform_facts=PlatformFacts(
            system=system,
            release="24.0.0",
            version="Darwin Kernel Version",
            machine=machine,
            processor="Apple M5",
            logical_cpu_count=10,
            python_version=python_version,
            python_executable="/Users/tester/.venv/bin/python",
        )
    )


def _collect_with_runner_results(
    results: dict[tuple[str, ...], CommandExecutionResult],
    *,
    config: DiagnosticsConfig | None = None,
    network_result: HealthCheckResult | None = None,
    platform_facts: PlatformFacts | None = None,
) -> Any:
    return _collect_with_overrides(
        command_runner=FakeCommandRunner(results=results),
        config=config,
        network_result=network_result,
        platform_facts=platform_facts,
    )


def _collect_with_overrides(
    *,
    command_runner: FakeCommandRunner | None = None,
    config: DiagnosticsConfig | None = None,
    network_result: HealthCheckResult | None = None,
    platform_facts: PlatformFacts | None = None,
    memory_bytes: int | None = 16 * 1024**3,
    disk_usage: DiskUsageStats | None = None,
) -> Any:
    effective_config = config or DiagnosticsConfig(
        core_url="https://core.example.com",
        sandbox_image_reference=(
            "registry.example.com/personal-ai-os/python-safe-offline@sha256:" + ("d" * 64)
        ),
    )
    effective_platform_facts = platform_facts or PlatformFacts(
        system="Darwin",
        release="24.0.0",
        version="Darwin Kernel Version",
        machine="arm64",
        processor="Apple M5",
        logical_cpu_count=10,
        python_version="3.12.4",
        python_executable="/Users/tester/.venv/bin/python",
    )
    effective_disk_usage = disk_usage or DiskUsageStats(
        total_bytes=200 * 1024**3,
        free_bytes=100 * 1024**3,
    )
    default_results = {
        ("docker", "version", "--format", "{{json .Client.Version}}"): _command_result(
            exit_code=0, stdout='"27.0.1"'
        ),
        ("docker", "info", "--format", "{{json .ServerVersion}}"): _command_result(
            exit_code=0, stdout='"27.0.1"'
        ),
        (
            "docker",
            "image",
            "inspect",
            effective_config.sandbox_image_reference or "",
        ): _command_result(exit_code=0, stdout="[]"),
        ("tailscale", "status", "--json"): _command_result(
            exit_code=0,
            stdout='{"BackendState":"Running","CurrentTailnet":{"Name":"example.ts.net"}}',
        ),
        ("system_profiler", "SPDisplaysDataType", "-json"): _command_result(
            exit_code=0,
            stdout='{"SPDisplaysDataType":[{"spdisplays_metal":"supported"}]}',
        ),
    }
    if command_runner is None:
        command_runner = FakeCommandRunner(results=default_results)
    effective_network_result = network_result or HealthCheckResult(
        ok=True,
        checked_url="https://core.example.com/health/ready",
        status_code=200,
        error_kind=None,
        error_message=None,
    )
    deps = DiagnosticsDependencies(
        command_runner=command_runner,
        network_client=FakeNetworkClient(effective_network_result),
        platform_facts_provider=lambda: effective_platform_facts,
        memory_bytes_provider=lambda: memory_bytes,
        disk_usage_provider=lambda path: effective_disk_usage,
        clock=lambda: FIXED_TIME,
        home_directory_provider=lambda: Path("/Users/tester"),
    )
    return collect_diagnostics_snapshot(effective_config, dependencies=deps)


def _check(snapshot: Any, check_id: str) -> Any:
    return next(item for item in snapshot.diagnostics if item.check_id == check_id)


def _command_result(
    *,
    exit_code: int | None = None,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
    truncated: bool = False,
    error_message: str | None = None,
) -> CommandExecutionResult:
    return CommandExecutionResult(
        argv=(),
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
        truncated=truncated,
        error_message=error_message,
    )
