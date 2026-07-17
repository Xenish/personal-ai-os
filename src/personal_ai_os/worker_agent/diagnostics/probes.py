from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx


@dataclass(frozen=True)
class ArchitectureFacts:
    host_architecture: str
    process_architecture: str
    translation_mode: str


@dataclass(frozen=True)
class PlatformFacts:
    system: str
    release: str
    version: str
    machine: str
    processor: str
    logical_cpu_count: int | None
    python_version: str
    python_executable: str


@dataclass(frozen=True)
class DiskUsageStats:
    total_bytes: int
    free_bytes: int


@dataclass(frozen=True)
class CommandExecutionResult:
    argv: tuple[str, ...]
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    error_message: str | None = None


@dataclass(frozen=True)
class HealthCheckResult:
    ok: bool
    checked_url: str
    status_code: int | None
    error_kind: str | None
    error_message: str | None


class CommandRunner(Protocol):
    def run(
        self,
        argv: list[str],
        *,
        timeout_seconds: float,
        maximum_output_bytes: int,
    ) -> CommandExecutionResult: ...


class NetworkClient(Protocol):
    def check_health(self, base_url: str, *, timeout_seconds: float) -> HealthCheckResult: ...


class SystemCommandRunner:
    def run(
        self,
        argv: list[str],
        *,
        timeout_seconds: float,
        maximum_output_bytes: int,
    ) -> CommandExecutionResult:
        if not argv:
            raise ValueError("argv must not be empty")
        completed_process: subprocess.CompletedProcess[str]
        try:
            completed_process = subprocess.run(
                argv,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=timeout_seconds,
            )
        except FileNotFoundError:
            return CommandExecutionResult(
                argv=tuple(argv),
                exit_code=None,
                stdout="",
                stderr="",
                timed_out=False,
                truncated=False,
                error_message="command not found",
            )
        except subprocess.TimeoutExpired as exc:
            stdout, stdout_truncated = _truncate_text(
                _coerce_output(exc.stdout),
                maximum_output_bytes,
            )
            stderr, stderr_truncated = _truncate_text(
                _coerce_output(exc.stderr),
                maximum_output_bytes,
            )
            return CommandExecutionResult(
                argv=tuple(argv),
                exit_code=None,
                stdout=stdout,
                stderr=stderr,
                timed_out=True,
                truncated=stdout_truncated or stderr_truncated,
                error_message="command timed out",
            )

        stdout, stdout_truncated = _truncate_text(completed_process.stdout, maximum_output_bytes)
        stderr, stderr_truncated = _truncate_text(completed_process.stderr, maximum_output_bytes)
        return CommandExecutionResult(
            argv=tuple(argv),
            exit_code=completed_process.returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=False,
            truncated=stdout_truncated or stderr_truncated,
            error_message=None,
        )


class HttpHealthClient:
    def check_health(self, base_url: str, *, timeout_seconds: float) -> HealthCheckResult:
        timeout = httpx.Timeout(timeout_seconds)
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            for suffix in ("/health/ready", "/health/live"):
                url = f"{base_url.rstrip('/')}{suffix}"
                try:
                    response = client.get(url)
                except httpx.ConnectError as exc:
                    return HealthCheckResult(
                        ok=False,
                        checked_url=url,
                        status_code=None,
                        error_kind="network_error",
                        error_message=str(exc),
                    )
                except httpx.TimeoutException as exc:
                    return HealthCheckResult(
                        ok=False,
                        checked_url=url,
                        status_code=None,
                        error_kind="timeout",
                        error_message=str(exc),
                    )
                except httpx.TransportError as exc:
                    return HealthCheckResult(
                        ok=False,
                        checked_url=url,
                        status_code=None,
                        error_kind="tls_error",
                        error_message=str(exc),
                    )

                if 200 <= response.status_code < 300:
                    return HealthCheckResult(
                        ok=True,
                        checked_url=url,
                        status_code=response.status_code,
                        error_kind=None,
                        error_message=None,
                    )
            return HealthCheckResult(
                ok=False,
                checked_url=f"{base_url.rstrip('/')}/health/live",
                status_code=response.status_code,
                error_kind="http_error",
                error_message=f"unexpected status {response.status_code}",
            )


def get_platform_facts() -> PlatformFacts:
    return PlatformFacts(
        system=platform.system(),
        release=platform.release(),
        version=platform.version(),
        machine=platform.machine(),
        processor=platform.processor(),
        logical_cpu_count=os.cpu_count(),
        python_version=platform.python_version(),
        python_executable=sys.executable,
    )


def get_total_memory_bytes() -> int | None:
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        page_count = os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None
    if not isinstance(page_size, int) or not isinstance(page_count, int):
        return None
    total_bytes = page_size * page_count
    return total_bytes if total_bytes > 0 else None


def get_disk_usage(path: str) -> DiskUsageStats:
    usage = shutil.disk_usage(path)
    return DiskUsageStats(total_bytes=usage.total, free_bytes=usage.free)


def utc_now() -> datetime:
    return datetime.now(UTC)


def get_home_directory() -> Path:
    return Path.home()


def detect_architecture_facts(
    *,
    platform_facts: PlatformFacts,
    command_runner: CommandRunner,
    command_timeout_seconds: float,
    maximum_output_bytes: int,
) -> ArchitectureFacts:
    process_architecture = _normalize_architecture_value(platform_facts.machine)
    if platform_facts.system != "Darwin":
        return ArchitectureFacts(
            host_architecture=process_architecture,
            process_architecture=process_architecture,
            translation_mode="native" if process_architecture != "unknown" else "unknown",
        )

    host_architecture = _detect_macos_host_architecture(
        platform_facts=platform_facts,
        command_runner=command_runner,
        command_timeout_seconds=command_timeout_seconds,
        maximum_output_bytes=maximum_output_bytes,
    )
    translation_mode = _detect_macos_translation_mode(
        host_architecture=host_architecture,
        process_architecture=process_architecture,
        command_runner=command_runner,
        command_timeout_seconds=command_timeout_seconds,
        maximum_output_bytes=maximum_output_bytes,
    )
    if host_architecture == "unknown" and process_architecture != "unknown":
        host_architecture = process_architecture
    return ArchitectureFacts(
        host_architecture=host_architecture,
        process_architecture=process_architecture,
        translation_mode=translation_mode,
    )


def _truncate_text(value: str, maximum_output_bytes: int) -> tuple[str, bool]:
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= maximum_output_bytes:
        return value, False
    truncated = encoded[:maximum_output_bytes].decode("utf-8", errors="replace")
    return truncated, True


def _coerce_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _detect_macos_host_architecture(
    *,
    platform_facts: PlatformFacts,
    command_runner: CommandRunner,
    command_timeout_seconds: float,
    maximum_output_bytes: int,
) -> str:
    result = command_runner.run(
        ["sysctl", "-n", "hw.optional.arm64"],
        timeout_seconds=command_timeout_seconds,
        maximum_output_bytes=maximum_output_bytes,
    )
    if result.exit_code == 0:
        value = result.stdout.strip()
        if value == "1":
            return "arm64"
        if value == "0":
            return "x86_64"
    release_upper = platform_facts.release.upper()
    version_upper = platform_facts.version.upper()
    if "ARM64" in release_upper or "ARM64" in version_upper:
        return "arm64"
    return _normalize_architecture_value(platform_facts.machine)


def _detect_macos_translation_mode(
    *,
    host_architecture: str,
    process_architecture: str,
    command_runner: CommandRunner,
    command_timeout_seconds: float,
    maximum_output_bytes: int,
) -> str:
    if host_architecture == "unknown" or process_architecture == "unknown":
        return "unknown"
    if host_architecture == process_architecture:
        return "native"
    result = command_runner.run(
        ["sysctl", "-n", "sysctl.proc_translated"],
        timeout_seconds=command_timeout_seconds,
        maximum_output_bytes=maximum_output_bytes,
    )
    if result.exit_code == 0 and result.stdout.strip() == "1":
        return "rosetta"
    return "unknown"


def _normalize_architecture_value(value: str) -> str:
    normalized = value.strip().lower()
    if normalized in {"arm64", "aarch64"}:
        return "arm64"
    if normalized in {"x86_64", "amd64", "i386"}:
        return "x86_64"
    return normalized or "unknown"
