from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from personal_ai_os.worker_agent.diagnostics.config import DiagnosticsConfig
from personal_ai_os.worker_agent.diagnostics.models import (
    DiagnosticCheckResult,
    DiagnosticSeverity,
    DiagnosticSnapshot,
    DiagnosticStatus,
)
from personal_ai_os.worker_agent.diagnostics.probes import (
    ArchitectureFacts,
    CommandExecutionResult,
    CommandRunner,
    HttpHealthClient,
    NetworkClient,
    PlatformFacts,
    SystemCommandRunner,
    detect_architecture_facts,
    get_disk_usage,
    get_home_directory,
    get_platform_facts,
    get_total_memory_bytes,
    utc_now,
)
from personal_ai_os.worker_agent.diagnostics.redaction import redact_public_value

DETECTOR_VERSION = "worker-agent-diagnostics-v1a"
CLI_EXIT_OK = 0
CLI_EXIT_BLOCKING_CHECKS = 1
CLI_EXIT_INTERNAL_FAILURE = 2
_ARCHITECTURE_PROBE_TIMEOUT_SECONDS = 1.0
_METAL_PROBE_TIMEOUT_SECONDS = 5.0
_TAILSCALE_PROBE_TIMEOUT_SECONDS = 3.0
_OPTIONAL_TOOL_PROBE_TIMEOUT_SECONDS = 2.0

_DIGEST_PINNED_IMAGE_PATTERN = re.compile(r"^[^:@]+(?:/[^:@]+)*(?::[^@]+)?@sha256:[0-9a-f]{64}$")
_LOCAL_IMAGE_ID_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_OPTIONAL_TOOL_COMMANDS: dict[str, list[str]] = {
    "ffmpeg": ["ffmpeg", "-version"],
    "ghostscript": ["gs", "--version"],
    "imagemagick": ["magick", "--version"],
    "libreoffice": ["libreoffice", "--version"],
    "ollama": ["ollama", "--version"],
}
_SUPPORTED_OPERATING_SYSTEM = "macos"
_SUPPORTED_ARCHITECTURE = "arm64"


@dataclass(frozen=True)
class DiagnosticsDependencies:
    command_runner: CommandRunner
    network_client: NetworkClient
    platform_facts_provider: Callable[[], PlatformFacts]
    memory_bytes_provider: Callable[[], int | None]
    disk_usage_provider: Callable[[str], Any]
    clock: Callable[[], datetime]
    home_directory_provider: Callable[[], Path]


def default_dependencies() -> DiagnosticsDependencies:
    return DiagnosticsDependencies(
        command_runner=SystemCommandRunner(),
        network_client=HttpHealthClient(),
        platform_facts_provider=get_platform_facts,
        memory_bytes_provider=get_total_memory_bytes,
        disk_usage_provider=get_disk_usage,
        clock=utc_now,
        home_directory_provider=get_home_directory,
    )


def collect_diagnostics_snapshot(
    config: DiagnosticsConfig,
    *,
    dependencies: DiagnosticsDependencies | None = None,
) -> DiagnosticSnapshot:
    deps = dependencies or default_dependencies()
    platform_facts = deps.platform_facts_provider()
    architecture_facts = detect_architecture_facts(
        platform_facts=platform_facts,
        command_runner=deps.command_runner,
        command_timeout_seconds=_ARCHITECTURE_PROBE_TIMEOUT_SECONDS,
        maximum_output_bytes=config.maximum_output_bytes,
    )
    checked_at = deps.clock()
    home_directory = deps.home_directory_provider()

    diagnostics = [
        _build_operating_system_check(platform_facts, checked_at=checked_at),
        _build_architecture_check(architecture_facts, checked_at=checked_at),
        _build_cpu_check(platform_facts, architecture_facts, checked_at=checked_at),
        _build_memory_check(platform_facts, deps.memory_bytes_provider(), checked_at=checked_at),
        _build_disk_check(
            config=config,
            disk_usage=deps.disk_usage_provider(config.disk_usage_path),
            checked_at=checked_at,
        ),
        _build_python_check(platform_facts, config=config, checked_at=checked_at),
    ]

    docker_cli_check = _build_docker_cli_check(config=config, deps=deps, checked_at=checked_at)
    diagnostics.append(docker_cli_check)
    docker_daemon_check = _build_docker_daemon_check(
        docker_cli_check=docker_cli_check,
        config=config,
        deps=deps,
        checked_at=checked_at,
    )
    diagnostics.append(docker_daemon_check)
    diagnostics.append(_build_core_url_check(config=config, deps=deps, checked_at=checked_at))
    diagnostics.append(_build_tailscale_check(config=config, deps=deps, checked_at=checked_at))
    sandbox_check = _build_sandbox_image_check(
        config=config,
        docker_daemon_check=docker_daemon_check,
        deps=deps,
        checked_at=checked_at,
    )
    diagnostics.append(sandbox_check)
    diagnostics.append(
        _build_metal_check(
            platform_facts,
            config=config,
            deps=deps,
            checked_at=checked_at,
        )
    )
    diagnostics.extend(_build_optional_tool_checks(config=config, deps=deps, checked_at=checked_at))

    diagnostics = _assign_capability_ids(diagnostics)
    diagnostics = sorted(diagnostics, key=lambda item: item.check_id)
    detected_capabilities = sorted(
        {capability_id for item in diagnostics for capability_id in item.capability_ids}
    )
    blocking_check_ids = [
        item.check_id for item in diagnostics if item.severity is DiagnosticSeverity.BLOCKING
    ]
    warnings = [
        f"{item.check_id}: {item.short_summary}"
        for item in diagnostics
        if item.severity in {DiagnosticSeverity.WARNING, DiagnosticSeverity.ERROR}
    ]

    snapshot = DiagnosticSnapshot(
        schema_version=1,
        generated_at=checked_at,
        worker_agent_version=_resolve_worker_agent_version(),
        operating_system=_normalize_operating_system(platform_facts.system),
        architecture=architecture_facts.host_architecture,
        diagnostics=diagnostics,
        detected_capabilities=detected_capabilities,
        blocking_check_ids=blocking_check_ids,
        warnings=warnings,
        redaction_applied=True,
    )
    redacted_payload = redact_public_value(
        snapshot.model_dump(mode="json"),
        home_directory=home_directory,
    )
    return DiagnosticSnapshot.model_validate(redacted_payload)


def render_snapshot_json(snapshot: DiagnosticSnapshot, *, pretty: bool) -> str:
    indent = 2 if pretty else None
    return json.dumps(snapshot.model_dump(mode="json"), indent=indent, sort_keys=True)


def _build_operating_system_check(
    platform_facts: PlatformFacts,
    *,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    normalized_system = _normalize_operating_system(platform_facts.system)
    supported = normalized_system == _SUPPORTED_OPERATING_SYSTEM
    status = DiagnosticStatus.INSTALLED if supported else DiagnosticStatus.INCOMPATIBLE
    severity = DiagnosticSeverity.INFO if supported else DiagnosticSeverity.BLOCKING
    return _check(
        check_id="operating_system",
        category="system",
        display_name="Operating System",
        status=status,
        severity=severity,
        required=True,
        checked_at=checked_at,
        observed_value={
            "platform": normalized_system,
            "release": platform_facts.release,
            "version": platform_facts.version,
        },
        expected_value={"supported_platform": _SUPPORTED_OPERATING_SYSTEM},
        remediation_code=None if supported else "unsupported_operating_system",
        remediation_hint=None if supported else "Use Worker Agent on macOS for V1.",
        short_summary=(
            f"{normalized_system} detected and supported."
            if supported
            else f"{normalized_system} detected; Worker Agent V1 targets macOS."
        ),
    )


def _build_architecture_check(
    architecture_facts: ArchitectureFacts,
    *,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    host_architecture = architecture_facts.host_architecture
    process_architecture = architecture_facts.process_architecture
    translation_mode = architecture_facts.translation_mode
    supported_host = host_architecture == _SUPPORTED_ARCHITECTURE
    translated_or_mismatched_process = supported_host and process_architecture != host_architecture
    rosetta_process = translated_or_mismatched_process and translation_mode == "rosetta"
    if supported_host:
        status = DiagnosticStatus.INSTALLED
        severity = (
            DiagnosticSeverity.WARNING
            if translated_or_mismatched_process
            else DiagnosticSeverity.INFO
        )
        remediation_code = (
            "native_arm64_runtime_recommended" if translated_or_mismatched_process else None
        )
        remediation_hint = (
            "Use a native arm64 Worker Agent runtime instead of translated x86_64 Python."
            if translated_or_mismatched_process
            else None
        )
        short_summary = (
            "Apple Silicon host detected; current process is running under Rosetta."
            if rosetta_process
            else "Apple Silicon host detected; current process is not native arm64."
            if translated_or_mismatched_process
            else "arm64 host detected and supported."
        )
    elif host_architecture == "x86_64":
        status = DiagnosticStatus.INCOMPATIBLE
        severity = DiagnosticSeverity.BLOCKING
        remediation_code = "unsupported_architecture"
        remediation_hint = "Use Apple Silicon for the initial Worker Agent target."
        short_summary = "x86_64 host detected; Apple Silicon is the initial target."
    else:
        status = DiagnosticStatus.UNAVAILABLE
        severity = DiagnosticSeverity.BLOCKING
        remediation_code = "unknown_architecture"
        remediation_hint = "Re-run diagnostics on the target machine."
        short_summary = "Host architecture could not be determined."
    return _check(
        check_id="architecture",
        category="system",
        display_name="Architecture",
        status=status,
        severity=severity,
        required=True,
        checked_at=checked_at,
        observed_value=host_architecture,
        expected_value=_SUPPORTED_ARCHITECTURE,
        remediation_code=remediation_code,
        remediation_hint=remediation_hint,
        short_summary=short_summary,
        metadata={
            "host_architecture": host_architecture,
            "process_architecture": process_architecture,
            "translation_mode": translation_mode,
        },
    )


def _build_cpu_check(
    platform_facts: PlatformFacts,
    architecture_facts: ArchitectureFacts,
    *,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    return _check(
        check_id="cpu",
        category="system",
        display_name="CPU",
        status=DiagnosticStatus.INSTALLED,
        severity=DiagnosticSeverity.INFO,
        required=True,
        checked_at=checked_at,
        observed_value={
            "logical_cpu_count": platform_facts.logical_cpu_count,
            "host_architecture": architecture_facts.host_architecture,
            "process_architecture": architecture_facts.process_architecture,
            "translation_mode": architecture_facts.translation_mode,
            "processor": platform_facts.processor or None,
        },
        expected_value=None,
        remediation_code=None,
        remediation_hint=None,
        short_summary="CPU information collected.",
    )


def _build_memory_check(
    platform_facts: PlatformFacts,
    total_memory_bytes: int | None,
    *,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    if total_memory_bytes is None:
        return _check(
            check_id="memory",
            category="system",
            display_name="Memory",
            status=DiagnosticStatus.UNKNOWN,
            severity=DiagnosticSeverity.WARNING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="memory_probe_unavailable",
            remediation_hint="Re-run diagnostics on the target machine.",
            short_summary="Memory could not be determined.",
        )
    memory_class = _memory_class(total_memory_bytes)
    return _check(
        check_id="memory",
        category="system",
        display_name="Memory",
        status=DiagnosticStatus.INSTALLED,
        severity=DiagnosticSeverity.INFO,
        required=True,
        checked_at=checked_at,
        observed_value={"total_bytes": total_memory_bytes, "memory_class": memory_class},
        expected_value=None,
        remediation_code=None,
        remediation_hint=None,
        capability_ids=[f"memory_class:{memory_class}"],
        short_summary=f"{memory_class} detected.",
        metadata={"platform": _normalize_operating_system(platform_facts.system)},
    )


def _build_disk_check(
    *,
    config: DiagnosticsConfig,
    disk_usage: Any,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    free_bytes = int(disk_usage.free_bytes)
    total_bytes = int(disk_usage.total_bytes)
    ok = free_bytes >= config.minimum_free_disk_bytes
    status = DiagnosticStatus.INSTALLED if ok else DiagnosticStatus.INCOMPATIBLE
    severity = DiagnosticSeverity.INFO if ok else DiagnosticSeverity.BLOCKING
    return _check(
        check_id="disk",
        category="system",
        display_name="Disk Space",
        status=status,
        severity=severity,
        required=True,
        checked_at=checked_at,
        observed_value={"free_bytes": free_bytes, "total_bytes": total_bytes},
        expected_value={"minimum_free_bytes": config.minimum_free_disk_bytes},
        remediation_code=None if ok else "insufficient_free_disk_space",
        remediation_hint=None if ok else "Free local disk space before starting Worker Agent.",
        short_summary="Free disk space meets the minimum requirement."
        if ok
        else "Free disk space is below the configured minimum.",
    )


def _build_python_check(
    platform_facts: PlatformFacts,
    *,
    config: DiagnosticsConfig,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    minimum_version = _parse_version_string(config.minimum_python_version)
    current_version = _parse_version_string(platform_facts.python_version)
    compatible = current_version >= minimum_version
    status = DiagnosticStatus.INSTALLED if compatible else DiagnosticStatus.INCOMPATIBLE
    severity = DiagnosticSeverity.INFO if compatible else DiagnosticSeverity.BLOCKING
    return _check(
        check_id="python_runtime",
        category="runtime",
        display_name="Python Runtime",
        status=status,
        severity=severity,
        required=True,
        checked_at=checked_at,
        observed_value={"version": platform_facts.python_version},
        expected_value={"minimum_version": config.minimum_python_version},
        version=platform_facts.python_version,
        remediation_code=None if compatible else "python_version_incompatible",
        remediation_hint=(
            None if compatible else "Use a Worker Agent build with Python 3.12 or newer."
        ),
        short_summary="Python runtime is compatible."
        if compatible
        else "Python runtime is below the minimum supported version.",
    )


def _build_docker_cli_check(
    *,
    config: DiagnosticsConfig,
    deps: DiagnosticsDependencies,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    result = deps.command_runner.run(
        ["docker", "version", "--format", "{{json .Client.Version}}"],
        timeout_seconds=config.command_timeout_seconds,
        maximum_output_bytes=config.maximum_output_bytes,
    )
    if result.error_message == "command not found":
        return _check(
            check_id="docker_cli",
            category="runtime",
            display_name="Docker CLI",
            status=DiagnosticStatus.MISSING,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="docker_cli_missing",
            remediation_hint="Install Docker Desktop or another compatible Docker CLI.",
            short_summary="Docker CLI is not installed.",
        )
    if result.timed_out:
        return _check(
            check_id="docker_cli",
            category="runtime",
            display_name="Docker CLI",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="docker_cli_timeout",
            remediation_hint="Retry after local system load decreases.",
            short_summary="Docker CLI probe timed out.",
            metadata=_command_metadata(result),
        )
    if result.exit_code != 0:
        return _check(
            check_id="docker_cli",
            category="runtime",
            display_name="Docker CLI",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="docker_cli_unavailable",
            remediation_hint="Verify Docker CLI is installed and runnable for the current user.",
            short_summary="Docker CLI did not respond successfully.",
            metadata=_command_metadata(result),
        )
    version_value = _extract_json_scalar(result.stdout) or result.stdout.strip() or None
    return _check(
        check_id="docker_cli",
        category="runtime",
        display_name="Docker CLI",
        status=DiagnosticStatus.INSTALLED,
        severity=DiagnosticSeverity.INFO,
        required=True,
        checked_at=checked_at,
        observed_value={"version": version_value},
        expected_value=None,
        version=None if version_value is None else str(version_value),
        remediation_code=None,
        remediation_hint=None,
        short_summary="Docker CLI is available.",
        metadata=_command_metadata(result),
    )


def _build_docker_daemon_check(
    *,
    docker_cli_check: DiagnosticCheckResult,
    config: DiagnosticsConfig,
    deps: DiagnosticsDependencies,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    if docker_cli_check.status is not DiagnosticStatus.INSTALLED:
        return _check(
            check_id="docker_daemon",
            category="runtime",
            display_name="Docker Daemon",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="docker_cli_required",
            remediation_hint="Resolve Docker CLI availability first.",
            short_summary="Docker daemon was not checked because Docker CLI is unavailable.",
        )
    result = deps.command_runner.run(
        ["docker", "info", "--format", "{{json .ServerVersion}}"],
        timeout_seconds=config.command_timeout_seconds,
        maximum_output_bytes=config.maximum_output_bytes,
    )
    if result.timed_out:
        return _check(
            check_id="docker_daemon",
            category="runtime",
            display_name="Docker Daemon",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="docker_daemon_timeout",
            remediation_hint="Start Docker and retry diagnostics.",
            short_summary="Docker daemon probe timed out.",
            metadata=_command_metadata(result),
        )
    if result.exit_code != 0:
        return _check(
            check_id="docker_daemon",
            category="runtime",
            display_name="Docker Daemon",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="docker_daemon_unavailable",
            remediation_hint="Start Docker Desktop and wait until the daemon becomes healthy.",
            short_summary="Docker daemon is not responding.",
            metadata=_command_metadata(result),
        )
    version_value = _extract_json_scalar(result.stdout) or result.stdout.strip() or None
    return _check(
        check_id="docker_daemon",
        category="runtime",
        display_name="Docker Daemon",
        status=DiagnosticStatus.INSTALLED,
        severity=DiagnosticSeverity.INFO,
        required=True,
        checked_at=checked_at,
        observed_value={"version": version_value},
        expected_value=None,
        version=None if version_value is None else str(version_value),
        remediation_code=None,
        remediation_hint=None,
        short_summary="Docker daemon is healthy.",
        metadata=_command_metadata(result),
    )


def _build_core_url_check(
    *,
    config: DiagnosticsConfig,
    deps: DiagnosticsDependencies,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    if config.core_url is None:
        return _check(
            check_id="core_url",
            category="network",
            display_name="Core URL",
            status=DiagnosticStatus.UNKNOWN,
            severity=DiagnosticSeverity.INFO,
            required=False,
            checked_at=checked_at,
            observed_value=None,
            expected_value={"scheme": "https"},
            remediation_code=None,
            remediation_hint="Provide a Core URL to validate network reachability.",
            short_summary="Core URL not provided.",
        )
    parsed = urlsplit(config.core_url)
    sanitized_url = _sanitize_url_for_output(config.core_url)
    is_local_host = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme not in {"http", "https"}:
        return _check(
            check_id="core_url",
            category="network",
            display_name="Core URL",
            status=DiagnosticStatus.INCOMPATIBLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value={"url": sanitized_url},
            expected_value={"scheme": "https"},
            remediation_code="invalid_core_url_scheme",
            remediation_hint="Use an absolute HTTPS Core URL.",
            short_summary="Core URL must use http or https.",
        )
    if parsed.scheme != "https":
        if not (config.allow_insecure_local_core and is_local_host):
            return _check(
                check_id="core_url",
                category="network",
                display_name="Core URL",
                status=DiagnosticStatus.INCOMPATIBLE,
                severity=DiagnosticSeverity.BLOCKING,
                required=True,
                checked_at=checked_at,
                observed_value={"url": sanitized_url},
                expected_value={"scheme": "https"},
                remediation_code="insecure_core_url_rejected",
                remediation_hint="Use HTTPS or enable local-development only for localhost.",
                short_summary="HTTP Core URL is rejected by default.",
            )
    if parsed.scheme == "http" and config.allow_insecure_local_core and not is_local_host:
        return _check(
            check_id="core_url",
            category="network",
            display_name="Core URL",
            status=DiagnosticStatus.INCOMPATIBLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value={"url": sanitized_url},
            expected_value={"local_http_allowed": True},
            remediation_code="non_local_http_core_rejected",
            remediation_hint="Limit insecure local-development mode to localhost only.",
            short_summary="HTTP Core URL is allowed only for localhost in local-development mode.",
        )
    health_result = deps.network_client.check_health(
        config.core_url,
        timeout_seconds=config.network_timeout_seconds,
    )
    if not health_result.ok:
        return _check(
            check_id="core_url",
            category="network",
            display_name="Core URL",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value={
                "url": _sanitize_url_for_output(health_result.checked_url),
                "status_code": health_result.status_code,
                "error_kind": health_result.error_kind,
            },
            expected_value={"reachable": True},
            remediation_code="core_unreachable",
            remediation_hint="Verify Core URL reachability and TLS configuration.",
            short_summary="Core health endpoint is unreachable.",
            metadata={"error_kind": health_result.error_kind},
        )
    return _check(
        check_id="core_url",
        category="network",
        display_name="Core URL",
        status=DiagnosticStatus.INSTALLED,
        severity=DiagnosticSeverity.INFO,
        required=True,
        checked_at=checked_at,
        observed_value={
            "url": _sanitize_url_for_output(health_result.checked_url),
            "status_code": health_result.status_code,
        },
        expected_value={"reachable": True},
        remediation_code=None,
        remediation_hint=None,
        short_summary="Core health endpoint is reachable.",
    )


def _build_tailscale_check(
    *,
    config: DiagnosticsConfig,
    deps: DiagnosticsDependencies,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    del config
    result = deps.command_runner.run(
        ["tailscale", "status", "--json"],
        timeout_seconds=_TAILSCALE_PROBE_TIMEOUT_SECONDS,
        maximum_output_bytes=4096,
    )
    if result.error_message == "command not found":
        return _check(
            check_id="tailscale",
            category="network",
            display_name="Tailscale",
            status=DiagnosticStatus.OPTIONAL,
            severity=DiagnosticSeverity.WARNING,
            required=False,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="tailscale_not_installed",
            remediation_hint=(
                "Install Tailscale if your Core is reachable only through the tailnet."
            ),
            short_summary="Tailscale CLI is not installed.",
        )
    if result.timed_out:
        return _check(
            check_id="tailscale",
            category="network",
            display_name="Tailscale",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.WARNING,
            required=False,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="tailscale_probe_timeout",
            remediation_hint="Retry diagnostics after Tailscale finishes starting.",
            short_summary="Tailscale status probe timed out.",
            metadata=_command_metadata(result),
        )
    if result.exit_code != 0:
        return _check(
            check_id="tailscale",
            category="network",
            display_name="Tailscale",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.WARNING,
            required=False,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="tailscale_status_unavailable",
            remediation_hint="Start Tailscale if tailnet connectivity is required.",
            short_summary="Tailscale status is unavailable.",
            metadata=_command_metadata(result),
        )
    payload = _safe_json_loads(result.stdout)
    backend_state = str(payload.get("BackendState", "")).lower()
    connected = backend_state == "running"
    if not connected:
        return _check(
            check_id="tailscale",
            category="network",
            display_name="Tailscale",
            status=DiagnosticStatus.OPTIONAL,
            severity=DiagnosticSeverity.WARNING,
            required=False,
            checked_at=checked_at,
            observed_value={"backend_state": backend_state or "unknown"},
            expected_value={"backend_state": "running"},
            remediation_code="tailscale_disconnected",
            remediation_hint="Connect Tailscale if the Core is tailnet-only.",
            short_summary="Tailscale is installed but not connected.",
        )
    return _check(
        check_id="tailscale",
        category="network",
        display_name="Tailscale",
        status=DiagnosticStatus.INSTALLED,
        severity=DiagnosticSeverity.INFO,
        required=False,
        checked_at=checked_at,
        observed_value={
            "backend_state": backend_state,
            "tailnet": payload.get("CurrentTailnet", {}).get("Name"),
        },
        expected_value=None,
        remediation_code=None,
        remediation_hint=None,
        short_summary="Tailscale is connected.",
    )


def _build_sandbox_image_check(
    *,
    config: DiagnosticsConfig,
    docker_daemon_check: DiagnosticCheckResult,
    deps: DiagnosticsDependencies,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    if config.sandbox_image_reference is None:
        return _check(
            check_id="sandbox_image",
            category="sandbox",
            display_name="Sandbox Image",
            status=DiagnosticStatus.UNKNOWN,
            severity=DiagnosticSeverity.WARNING,
            required=True,
            checked_at=checked_at,
            observed_value=None,
            expected_value={"reference_type": "digest_pinned"},
            remediation_code="sandbox_image_reference_missing",
            remediation_hint=(
                "Configure a sandbox image reference before enabling python_script workloads."
            ),
            short_summary="Sandbox image reference not provided.",
        )
    if not _is_valid_immutable_image_reference(config.sandbox_image_reference):
        return _check(
            check_id="sandbox_image",
            category="sandbox",
            display_name="Sandbox Image",
            status=DiagnosticStatus.INCOMPATIBLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value={"reference": config.sandbox_image_reference},
            expected_value={"reference_type": "digest_pinned_or_local_image_id"},
            remediation_code="sandbox_image_reference_invalid",
            remediation_hint="Use a digest-pinned image reference or immutable local image id.",
            short_summary="Sandbox image reference is not immutable.",
        )
    if docker_daemon_check.status is not DiagnosticStatus.INSTALLED:
        return _check(
            check_id="sandbox_image",
            category="sandbox",
            display_name="Sandbox Image",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value={"reference": config.sandbox_image_reference},
            expected_value=None,
            remediation_code="docker_daemon_required",
            remediation_hint="Resolve Docker availability before validating the sandbox image.",
            short_summary="Sandbox image was not checked because Docker is unavailable.",
        )
    result = deps.command_runner.run(
        ["docker", "image", "inspect", config.sandbox_image_reference],
        timeout_seconds=config.command_timeout_seconds,
        maximum_output_bytes=config.maximum_output_bytes,
    )
    if result.timed_out:
        return _check(
            check_id="sandbox_image",
            category="sandbox",
            display_name="Sandbox Image",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value={"reference": config.sandbox_image_reference},
            expected_value={"present_locally": True},
            remediation_code="sandbox_image_probe_timeout",
            remediation_hint="Retry after Docker becomes responsive.",
            short_summary="Sandbox image probe timed out.",
            metadata=_command_metadata(result),
        )
    if result.exit_code != 0:
        return _check(
            check_id="sandbox_image",
            category="sandbox",
            display_name="Sandbox Image",
            status=DiagnosticStatus.MISSING,
            severity=DiagnosticSeverity.BLOCKING,
            required=True,
            checked_at=checked_at,
            observed_value={"reference": config.sandbox_image_reference},
            expected_value={"present_locally": True},
            remediation_code="sandbox_image_missing",
            remediation_hint=(
                "Load the approved sandbox image locally before starting Worker Agent."
            ),
            short_summary="Sandbox image is not present locally.",
            metadata=_command_metadata(result),
        )
    return _check(
        check_id="sandbox_image",
        category="sandbox",
        display_name="Sandbox Image",
        status=DiagnosticStatus.INSTALLED,
        severity=DiagnosticSeverity.INFO,
        required=True,
        checked_at=checked_at,
        observed_value={"reference": config.sandbox_image_reference},
        expected_value={"present_locally": True},
        remediation_code=None,
        remediation_hint=None,
        short_summary="Sandbox image is present locally.",
        metadata=_command_metadata(result),
    )


def _build_metal_check(
    platform_facts: PlatformFacts,
    *,
    config: DiagnosticsConfig,
    deps: DiagnosticsDependencies,
    checked_at: datetime,
) -> DiagnosticCheckResult:
    del config
    if _normalize_operating_system(platform_facts.system) != "macos":
        return _check(
            check_id="metal",
            category="hardware",
            display_name="Metal",
            status=DiagnosticStatus.OPTIONAL,
            severity=DiagnosticSeverity.INFO,
            required=False,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code=None,
            remediation_hint=None,
            short_summary="Metal probe is only relevant on macOS.",
        )
    result = deps.command_runner.run(
        ["system_profiler", "SPDisplaysDataType", "-json"],
        timeout_seconds=_METAL_PROBE_TIMEOUT_SECONDS,
        maximum_output_bytes=4096,
    )
    if result.error_message == "command not found":
        return _check(
            check_id="metal",
            category="hardware",
            display_name="Metal",
            status=DiagnosticStatus.OPTIONAL,
            severity=DiagnosticSeverity.WARNING,
            required=False,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="metal_probe_unavailable",
            remediation_hint="Re-run diagnostics on a standard macOS environment.",
            short_summary="Metal probe command is unavailable.",
        )
    if result.exit_code != 0:
        return _check(
            check_id="metal",
            category="hardware",
            display_name="Metal",
            status=DiagnosticStatus.UNAVAILABLE,
            severity=DiagnosticSeverity.WARNING,
            required=False,
            checked_at=checked_at,
            observed_value=None,
            expected_value=None,
            remediation_code="metal_probe_failed",
            remediation_hint="Retry diagnostics after the system display services are ready.",
            short_summary="Metal probe did not complete successfully.",
            metadata=_command_metadata(result),
        )
    payload = result.stdout.lower()
    metal_available = "spdisplays_metal" in payload and "supported" in payload
    status = DiagnosticStatus.INSTALLED if metal_available else DiagnosticStatus.OPTIONAL
    severity = DiagnosticSeverity.INFO if metal_available else DiagnosticSeverity.WARNING
    return _check(
        check_id="metal",
        category="hardware",
        display_name="Metal",
        status=status,
        severity=severity,
        required=False,
        checked_at=checked_at,
        observed_value={"available": metal_available},
        expected_value=None,
        remediation_code=None if metal_available else "metal_not_available",
        remediation_hint=(
            None if metal_available else "Metal-dependent capabilities remain unavailable."
        ),
        short_summary="Metal is available." if metal_available else "Metal is not available.",
    )


def _build_optional_tool_checks(
    *,
    config: DiagnosticsConfig,
    deps: DiagnosticsDependencies,
    checked_at: datetime,
) -> list[DiagnosticCheckResult]:
    results: list[DiagnosticCheckResult] = []
    for tool_name in sorted(_OPTIONAL_TOOL_COMMANDS):
        required = tool_name in set(config.required_optional_tools)
        result = deps.command_runner.run(
            list(_OPTIONAL_TOOL_COMMANDS[tool_name]),
            timeout_seconds=min(
                config.command_timeout_seconds,
                _OPTIONAL_TOOL_PROBE_TIMEOUT_SECONDS,
            ),
            maximum_output_bytes=config.maximum_output_bytes,
        )
        if result.error_message == "command not found":
            results.append(
                _check(
                    check_id=f"optional_tool:{tool_name}",
                    category="optional_tool",
                    display_name=tool_name.title(),
                    status=DiagnosticStatus.MISSING if required else DiagnosticStatus.OPTIONAL,
                    severity=DiagnosticSeverity.BLOCKING if required else DiagnosticSeverity.INFO,
                    required=required,
                    checked_at=checked_at,
                    observed_value=None,
                    expected_value=None,
                    remediation_code=f"{tool_name}_missing",
                    remediation_hint=f"Install {tool_name} if you need that optional capability.",
                    short_summary=f"{tool_name} is not installed.",
                )
            )
            continue
        if result.timed_out or result.exit_code not in {0, None}:
            results.append(
                _check(
                    check_id=f"optional_tool:{tool_name}",
                    category="optional_tool",
                    display_name=tool_name.title(),
                    status=DiagnosticStatus.UNAVAILABLE if required else DiagnosticStatus.OPTIONAL,
                    severity=DiagnosticSeverity.BLOCKING
                    if required
                    else DiagnosticSeverity.WARNING,
                    required=required,
                    checked_at=checked_at,
                    observed_value=None,
                    expected_value=None,
                    remediation_code=f"{tool_name}_unavailable",
                    remediation_hint=f"Verify {tool_name} is runnable for the current user.",
                    short_summary=f"{tool_name} is installed but unavailable.",
                    metadata=_command_metadata(result),
                )
            )
            continue
        version_value = _first_non_empty_line(result.stdout) or _first_non_empty_line(result.stderr)
        results.append(
            _check(
                check_id=f"optional_tool:{tool_name}",
                category="optional_tool",
                display_name=tool_name.title(),
                status=DiagnosticStatus.INSTALLED,
                severity=DiagnosticSeverity.INFO,
                required=required,
                checked_at=checked_at,
                observed_value={"version": version_value},
                expected_value=None,
                version=version_value,
                remediation_code=None,
                remediation_hint=None,
                short_summary=f"{tool_name} is available.",
                metadata=_command_metadata(result),
            )
        )
    return results


def _assign_capability_ids(
    diagnostics: list[DiagnosticCheckResult],
) -> list[DiagnosticCheckResult]:
    by_check_id = {item.check_id: item for item in diagnostics}
    updated: list[DiagnosticCheckResult] = []
    docker_ready = (
        by_check_id["docker_cli"].status is DiagnosticStatus.INSTALLED
        and by_check_id["docker_daemon"].status is DiagnosticStatus.INSTALLED
    )
    sandbox_ready = by_check_id["sandbox_image"].status is DiagnosticStatus.INSTALLED
    metal_ready = by_check_id["metal"].status is DiagnosticStatus.INSTALLED
    for item in diagnostics:
        capability_ids = list(item.capability_ids)
        if item.check_id == "architecture" and item.status is DiagnosticStatus.INSTALLED:
            host_architecture = str(item.metadata.get("host_architecture", item.observed_value))
            capability_ids.append(f"arch:{host_architecture}")
        if item.check_id == "docker_daemon" and docker_ready:
            capability_ids.append("docker")
        if item.check_id == "sandbox_image" and docker_ready and sandbox_ready:
            capability_ids.append("python_script_v1")
        if item.check_id == "metal" and metal_ready:
            capability_ids.append("metal")
        if item.check_id.startswith("optional_tool:") and item.status is DiagnosticStatus.INSTALLED:
            tool_name = item.check_id.split(":", maxsplit=1)[1]
            capability_ids.append(f"tool:{tool_name}")
        updated.append(item.model_copy(update={"capability_ids": sorted(set(capability_ids))}))
    return updated


def _check(
    *,
    check_id: str,
    category: str,
    display_name: str,
    status: DiagnosticStatus,
    severity: DiagnosticSeverity,
    required: bool,
    checked_at: datetime,
    observed_value: Any,
    expected_value: Any,
    remediation_code: str | None,
    remediation_hint: str | None,
    short_summary: str,
    capability_ids: list[str] | None = None,
    version: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> DiagnosticCheckResult:
    return DiagnosticCheckResult(
        check_id=check_id,
        category=category,
        display_name=display_name,
        status=status,
        severity=severity,
        required=required,
        user_facing_status=_user_facing_status(status),
        short_summary=short_summary,
        observed_value=observed_value,
        expected_value=expected_value,
        version=version,
        detector_version=DETECTOR_VERSION,
        checked_at=checked_at,
        remediation_code=remediation_code,
        remediation_hint=remediation_hint,
        capability_ids=sorted(set(capability_ids or [])),
        metadata=metadata or {},
    )


def _user_facing_status(status: DiagnosticStatus) -> str:
    return {
        DiagnosticStatus.INSTALLED: "Ready",
        DiagnosticStatus.MISSING: "Missing",
        DiagnosticStatus.INCOMPATIBLE: "Incompatible",
        DiagnosticStatus.UNAVAILABLE: "Unavailable",
        DiagnosticStatus.OPTIONAL: "Optional",
        DiagnosticStatus.APPROVAL_REQUIRED: "Approval Required",
        DiagnosticStatus.UNKNOWN: "Unknown",
        DiagnosticStatus.ERROR: "Error",
    }[status]


def _normalize_operating_system(value: str) -> str:
    normalized = value.strip().lower()
    if normalized == "darwin":
        return "macos"
    if normalized == "windows":
        return "windows"
    if normalized == "linux":
        return "linux"
    return normalized or "unknown"


def _normalize_architecture(value: str) -> str:
    normalized = value.strip().lower()
    if normalized in {"arm64", "aarch64"}:
        return "arm64"
    if normalized in {"x86_64", "amd64"}:
        return "x86_64"
    return normalized or "unknown"


def _memory_class(total_memory_bytes: int) -> str:
    gib = total_memory_bytes / (1024**3)
    if gib < 8:
        return "under_8_gb"
    if gib < 16:
        return "8_to_15_gb"
    if gib < 32:
        return "16_to_31_gb"
    if gib < 64:
        return "32_to_63_gb"
    return "64_gb_plus"


def _parse_version_string(value: str) -> tuple[int, int, int]:
    parts = [part for part in value.strip().split(".") if part]
    normalized = [int(part) for part in parts[:3]]
    while len(normalized) < 3:
        normalized.append(0)
    return tuple(normalized)  # type: ignore[return-value]


def _resolve_worker_agent_version() -> str:
    try:
        return package_version("personal-ai-os")
    except PackageNotFoundError:
        return "0.1.0"


def _extract_json_scalar(value: str) -> str | None:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, (str, int, float)):
        return str(parsed)
    return None


def _safe_json_loads(value: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _first_non_empty_line(value: str) -> str | None:
    for line in value.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _command_metadata(result: CommandExecutionResult) -> dict[str, Any]:
    return {
        "argv": list(result.argv),
        "exit_code": result.exit_code,
        "timed_out": result.timed_out,
        "truncated": result.truncated,
    }


def _sanitize_url_for_output(value: str) -> str:
    parsed = urlsplit(value)
    netloc = parsed.hostname or parsed.netloc
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    query = "<redacted>" if parsed.query else ""
    return parsed._replace(netloc=netloc, query=query, fragment="").geturl()


def _is_valid_immutable_image_reference(value: str) -> bool:
    return bool(
        _DIGEST_PINNED_IMAGE_PATTERN.fullmatch(value) or _LOCAL_IMAGE_ID_PATTERN.fullmatch(value)
    )
