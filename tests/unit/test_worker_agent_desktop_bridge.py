from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from personal_ai_os.worker_agent.desktop_bridge import (
    DesktopBridgeService,
    DesktopOverallState,
)
from personal_ai_os.worker_agent.desktop_bridge.models import DesktopLifecycleOperation
from personal_ai_os.worker_agent.desktop_bridge.service import CommandExecutionResult

FIXED_NOW = datetime(2026, 7, 17, 12, 0, tzinfo=UTC)


class FakeCommandRunner:
    def __init__(
        self,
        payloads: dict[tuple[str, ...], CommandExecutionResult],
        *,
        delays: dict[tuple[str, ...], float] | None = None,
    ) -> None:
        self._payloads = payloads
        self._delays = delays or {}
        self.calls: list[tuple[str, ...]] = []

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout_seconds: float,
    ) -> CommandExecutionResult:
        del cwd, timeout_seconds
        key = tuple(argv[2:])
        self.calls.append(key)
        if key in self._delays:
            await asyncio.sleep(self._delays[key])
        return self._payloads[key]


def _json_result(payload: object, *, exit_code: int = 0) -> CommandExecutionResult:
    return CommandExecutionResult(
        exit_code=exit_code,
        stdout=json.dumps(payload),
        stderr="",
    )


def _http_factory(
    *,
    ready_ok: bool = True,
    worker_payload: dict[str, object] | None = None,
) -> Any:
    def factory(base_url: str, credential: str) -> httpx.AsyncClient:
        del base_url

        async def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/health/ready":
                if ready_ok:
                    return httpx.Response(200, json={"status": "ok"})
                return httpx.Response(503, json={"detail": "down"})
            if request.url.path == "/api/v1/workers/me":
                if credential != "worker-secret":
                    return httpx.Response(403, json={"detail": "invalid worker credential"})
                return httpx.Response(200, json=worker_payload or {})
            raise AssertionError(f"unexpected path {request.url.path}")

        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://testserver",
        )

    return factory


def _build_command_payloads(
    *,
    profiles_list: list[dict[str, object]] | None = None,
    profile_details: dict[str, dict[str, object]] | None = None,
    supervisor_payload: object | None = None,
    launch_payload: object | None = None,
    diagnostics_payload: object | None = None,
    private_env: dict[str, str] | None = None,
) -> dict[tuple[str, ...], CommandExecutionResult]:
    profile_list = (
        profiles_list
        if profiles_list is not None
        else [
            {
                "profile_id": "macbook-air-3",
                "core_url": "http://127.0.0.1:8000",
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "saved_at": "2026-07-17T11:00:00+00:00",
                "credential_store_backend": "keychain",
                "legacy_configuration_detected": False,
                "is_default": True,
            }
        ]
    )
    details = (
        profile_details
        if profile_details is not None
        else (
            {
                "macbook-air-3": {
                    "profile_id": "macbook-air-3",
                    "display_name": "MacBook-Air-3",
                    "core_url": "http://127.0.0.1:8000",
                    "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                    "credential_store_backend": "keychain",
                    "agent_version": "1.2.3",
                    "saved_at": "2026-07-17T11:00:00+00:00",
                    "legacy_configuration_detected": False,
                    "runtime_configuration": {
                        "worker_heartbeat_interval_seconds": 15,
                        "sandbox_workspace_root": "/Users/test/workspace",
                    },
                }
            }
            if profile_list
            else {}
        )
    )
    payloads: dict[tuple[str, ...], CommandExecutionResult] = {
        ("apps.worker_agent_profiles.main", "--pretty", "list"): _json_result(profile_list),
        (
            "apps.worker_agent_launch_agent.main",
            "--pretty",
            "--runtime-dir",
            str(Path.home() / ".local/state/personal-ai-os"),
            "status",
        ): _json_result(
            launch_payload
            or {
                "runtime_state": "running",
                "loaded": True,
                "selected_profile_id": "macbook-air-3",
                "supervisor_pid": 1111,
                "config_version": 1,
                "last_validation_errors": [],
            }
        ),
        (
            "apps.worker_agent_supervisor.main",
            "--pretty",
            "--runtime-dir",
            str(Path.home() / ".local/state/personal-ai-os"),
            "status",
        ): _json_result(
            supervisor_payload
            or {
                "ok": True,
                "result": {
                    "state": "running",
                    "selected_profile_id": "macbook-air-3",
                    "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                    "process": {
                        "pid": 1234,
                        "started_at": "2026-07-17T11:59:00+00:00",
                        "last_exit_at": None,
                        "last_exit_code": None,
                        "agent_version": "1.2.3",
                    },
                    "restart_count": 0,
                    "next_restart_at": None,
                    "last_error_code": None,
                    "recent_events": ["worker token=secret"],
                    "recent_logs": ["path=/Users/test/runtime"],
                },
            }
        ),
        ("-c",): _json_result(private_env or {"WORKER_BEARER_TOKEN": "worker-secret"}),
    }
    for profile_id, payload in details.items():
        payloads[("apps.worker_agent_profiles.main", "--pretty", "show", profile_id)] = (
            _json_result(payload)
        )
        payloads[
            (
                "apps.worker_agent_profiles.main",
                "--pretty",
                "check-launch",
                profile_id,
            )
        ] = _json_result({"redacted_environment": {"WORKER_BEARER_TOKEN": "<redacted>"}})
        payloads[
            (
                "apps.worker_agent_profiles.main",
                "--pretty",
                "set-default",
                profile_id,
            )
        ] = _json_result(payload)
        payloads[
            (
                "apps.worker_agent_diagnostics.main",
                "--pretty",
                "--core-url",
                str(payload["core_url"]),
                "--local-development",
            )
        ] = _json_result(
            diagnostics_payload
            or {
                "diagnostics": [
                    {
                        "check_id": "core_url",
                        "category": "network",
                        "display_name": "Core URL",
                        "status": "installed",
                        "severity": "info",
                        "required": True,
                        "user_facing_status": "ok",
                        "short_summary": "Core is reachable.",
                        "observed_value": None,
                        "expected_value": None,
                        "version": None,
                        "detector_version": "worker-agent-diagnostics-v1a",
                        "checked_at": "2026-07-17T12:00:00+00:00",
                        "remediation_code": None,
                        "remediation_hint": None,
                        "capability_ids": [],
                        "metadata": {},
                    }
                ]
            }
        )
    return payloads


class FlexibleRunner(FakeCommandRunner):
    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout_seconds: float,
    ) -> CommandExecutionResult:
        del cwd, timeout_seconds
        key = tuple(argv[2:])
        self.calls.append(key)
        if len(argv) > 1 and argv[1] == "-c":
            return self._payloads[("-c",)]
        if key in self._delays:
            await asyncio.sleep(self._delays[key])
        return self._payloads[key]


async def test_aggregate_status_healthy(tmp_path: Path) -> None:
    payloads = _build_command_payloads()
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "online",
                "approved_capabilities": ["docker"],
                "effective_capabilities": ["docker"],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.HEALTHY
    assert status.worker.heartbeat.freshness.value == "fresh"
    assert status.supervisor.recent_logs[0] == "<redacted-path>"
    assert "secret" not in status.supervisor.recent_events[0]


async def test_aggregate_status_degraded_when_supervisor_ipc_malformed(tmp_path: Path) -> None:
    payloads = _build_command_payloads(
        supervisor_payload={
            "code": "IPC_PROTOCOL_ERROR",
            "message": "supervisor IPC response was malformed",
        }
    )
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "online",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.DEGRADED
    assert status.worker.state.value == "online"
    assert status.supervisor.state.value == "unavailable"
    assert status.supervisor.error_code == "IPC_PROTOCOL_ERROR"


async def test_single_non_default_profile_resolves_automatically(tmp_path: Path) -> None:
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(
            _build_command_payloads(
                profiles_list=[
                    {
                        "profile_id": "macbook-air-3",
                        "core_url": "http://127.0.0.1:8000",
                        "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                        "saved_at": "2026-07-17T11:00:00+00:00",
                        "credential_store_backend": "keychain",
                        "legacy_configuration_detected": True,
                        "is_default": False,
                    }
                ]
            )
        ),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "online",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.HEALTHY
    assert status.profile is not None
    assert status.profile.profile_id == "macbook-air-3"
    assert any(issue.code == "LEGACY_CONFIGURATION_DETECTED" for issue in status.warnings)


async def test_no_profiles_return_pairing_required(tmp_path: Path) -> None:
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(
            _build_command_payloads(
                profiles_list=[],
                profile_details={},
                launch_payload={
                    "runtime_state": "not_installed",
                    "loaded": False,
                    "selected_profile_id": None,
                    "supervisor_pid": None,
                    "config_version": None,
                    "last_validation_errors": [],
                },
            )
        ),
        http_client_factory=_http_factory(worker_payload={}),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.PAIRING_REQUIRED


async def test_core_unavailable_returns_unreachable(tmp_path: Path) -> None:
    payloads = _build_command_payloads(
        launch_payload={
            "runtime_state": "running",
            "loaded": True,
            "selected_profile_id": "macbook-air-3",
            "supervisor_pid": 1111,
            "config_version": 1,
            "last_validation_errors": [],
        }
    )
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(
            ready_ok=False,
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "offline",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=120)).isoformat(),
            },
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.UNREACHABLE


async def test_explicit_profile_resolves_requested_profile(tmp_path: Path) -> None:
    payloads = _build_command_payloads(
        profiles_list=[
            {
                "profile_id": "primary",
                "core_url": "http://127.0.0.1:8000",
                "worker_id": "11111111-1111-1111-1111-111111111111",
                "saved_at": "2026-07-17T11:00:00+00:00",
                "credential_store_backend": "keychain",
                "legacy_configuration_detected": False,
                "is_default": False,
            },
            {
                "profile_id": "secondary",
                "core_url": "http://127.0.0.1:8001",
                "worker_id": "22222222-2222-2222-2222-222222222222",
                "saved_at": "2026-07-17T11:05:00+00:00",
                "credential_store_backend": "keychain",
                "legacy_configuration_detected": False,
                "is_default": True,
            },
        ],
        profile_details={
            "primary": {
                "profile_id": "primary",
                "display_name": "Primary",
                "core_url": "http://127.0.0.1:8000",
                "worker_id": "11111111-1111-1111-1111-111111111111",
                "credential_store_backend": "keychain",
                "agent_version": "1.2.3",
                "saved_at": "2026-07-17T11:00:00+00:00",
                "legacy_configuration_detected": False,
                "runtime_configuration": {},
            },
            "secondary": {
                "profile_id": "secondary",
                "display_name": "Secondary",
                "core_url": "http://127.0.0.1:8001",
                "worker_id": "22222222-2222-2222-2222-222222222222",
                "credential_store_backend": "keychain",
                "agent_version": "1.2.3",
                "saved_at": "2026-07-17T11:05:00+00:00",
                "legacy_configuration_detected": False,
                "runtime_configuration": {},
            },
        },
    )
    service = DesktopBridgeService(
        repo_root=tmp_path,
        explicit_profile_id="primary",
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "11111111-1111-1111-1111-111111111111",
                "display_name": "Primary",
                "state": "online",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.profile is not None
    assert status.profile.profile_id == "primary"
    assert status.core.checked_url == "http://127.0.0.1:8000/health/ready"


async def test_launch_agent_selected_profile_has_priority(tmp_path: Path) -> None:
    payloads = _build_command_payloads(
        profiles_list=[
            {
                "profile_id": "primary",
                "core_url": "http://127.0.0.1:8000",
                "worker_id": "11111111-1111-1111-1111-111111111111",
                "saved_at": "2026-07-17T11:00:00+00:00",
                "credential_store_backend": "keychain",
                "legacy_configuration_detected": False,
                "is_default": True,
            },
            {
                "profile_id": "secondary",
                "core_url": "http://127.0.0.1:8001",
                "worker_id": "22222222-2222-2222-2222-222222222222",
                "saved_at": "2026-07-17T11:05:00+00:00",
                "credential_store_backend": "keychain",
                "legacy_configuration_detected": False,
                "is_default": False,
            },
        ],
        profile_details={
            "primary": {
                "profile_id": "primary",
                "display_name": "Primary",
                "core_url": "http://127.0.0.1:8000",
                "worker_id": "11111111-1111-1111-1111-111111111111",
                "credential_store_backend": "keychain",
                "agent_version": "1.2.3",
                "saved_at": "2026-07-17T11:00:00+00:00",
                "legacy_configuration_detected": False,
                "runtime_configuration": {},
            },
            "secondary": {
                "profile_id": "secondary",
                "display_name": "Secondary",
                "core_url": "http://127.0.0.1:8001",
                "worker_id": "22222222-2222-2222-2222-222222222222",
                "credential_store_backend": "keychain",
                "agent_version": "1.2.3",
                "saved_at": "2026-07-17T11:05:00+00:00",
                "legacy_configuration_detected": False,
                "runtime_configuration": {},
            },
        },
        launch_payload={
            "runtime_state": "running",
            "loaded": True,
            "selected_profile_id": "secondary",
            "supervisor_pid": 1111,
            "config_version": 1,
            "last_validation_errors": [],
        },
    )
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "22222222-2222-2222-2222-222222222222",
                "display_name": "Secondary",
                "state": "online",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.profile is not None
    assert status.profile.profile_id == "secondary"


async def test_multiple_profiles_without_selection_return_profile_selection_required(
    tmp_path: Path,
) -> None:
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(
            _build_command_payloads(
                profiles_list=[
                    {
                        "profile_id": "primary",
                        "core_url": "http://127.0.0.1:8000",
                        "worker_id": "11111111-1111-1111-1111-111111111111",
                        "saved_at": "2026-07-17T11:00:00+00:00",
                        "credential_store_backend": "keychain",
                        "legacy_configuration_detected": False,
                        "is_default": False,
                    },
                    {
                        "profile_id": "secondary",
                        "core_url": "http://127.0.0.1:8001",
                        "worker_id": "22222222-2222-2222-2222-222222222222",
                        "saved_at": "2026-07-17T11:05:00+00:00",
                        "credential_store_backend": "keychain",
                        "legacy_configuration_detected": False,
                        "is_default": False,
                    },
                ],
                launch_payload={
                    "runtime_state": "not_installed",
                    "loaded": False,
                    "selected_profile_id": None,
                    "supervisor_pid": None,
                    "config_version": None,
                    "last_validation_errors": [],
                },
            )
        ),
        http_client_factory=_http_factory(worker_payload={}),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.PROFILE_SELECTION_REQUIRED
    assert status.errors[0].code == "PROFILE_SELECTION_REQUIRED"


async def test_invalid_explicit_profile_returns_typed_not_found(tmp_path: Path) -> None:
    payloads = _build_command_payloads()
    payloads[("apps.worker_agent_profiles.main", "--pretty", "show", "missing")] = _json_result(
        {"code": "PROFILE_NOT_FOUND", "message": "worker profile was not found"},
        exit_code=1,
    )
    service = DesktopBridgeService(
        repo_root=tmp_path,
        explicit_profile_id="missing",
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(worker_payload={}),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.PAIRING_REQUIRED
    assert status.errors[0].code == "PROFILE_NOT_FOUND"


async def test_launch_agent_stopped_returns_stopped(tmp_path: Path) -> None:
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(
            _build_command_payloads(
                launch_payload={
                    "runtime_state": "loaded_stopped",
                    "loaded": True,
                    "selected_profile_id": "macbook-air-3",
                    "supervisor_pid": None,
                    "config_version": 1,
                    "last_validation_errors": [],
                }
            )
        ),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "offline",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": None,
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.STOPPED


async def test_draining_worker_returns_maintenance(tmp_path: Path) -> None:
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(_build_command_payloads()),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "draining",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.schema_version == 1
    assert status.bridge_version == "1.0.0"
    assert status.overall_state is DesktopOverallState.MAINTENANCE
    assert status.maintenance_reason is not None
    assert status.maintenance_reason.value == "draining"


async def test_command_timeout_degrades_status(tmp_path: Path) -> None:
    payloads = _build_command_payloads()
    payloads[
        (
            "apps.worker_agent_supervisor.main",
            "--pretty",
            "--runtime-dir",
            str(Path.home() / ".local/state/personal-ai-os"),
            "status",
        )
    ] = CommandExecutionResult(exit_code=124, stdout="", stderr="", timed_out=True)
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "online",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()

    assert status.overall_state is DesktopOverallState.DEGRADED
    assert status.supervisor.error_code == "COMMAND_TIMEOUT"


async def test_list_profiles_is_safe_and_redacted(tmp_path: Path) -> None:
    payloads = _build_command_payloads(
        profiles_list=[
            {
                "profile_id": "macbook-air-3",
                "display_name": "MacBook-Air-3",
                "core_url": "http://127.0.0.1:8000",
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "saved_at": "2026-07-17T11:00:00+00:00",
                "credential_store_backend": "keychain",
                "legacy_configuration_detected": False,
                "is_default": False,
                "worker_bearer_token": "should-not-appear",
            }
        ]
    )
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=FlexibleRunner(payloads),
        http_client_factory=_http_factory(worker_payload={}),
        clock=lambda: FIXED_NOW,
    )

    profiles = await service.list_profiles()

    assert len(profiles) == 1
    assert profiles[0].profile_id == "macbook-air-3"
    assert not hasattr(profiles[0], "worker_bearer_token")


async def test_lifecycle_operation_uses_same_resolved_profile_as_status(tmp_path: Path) -> None:
    payloads = _build_command_payloads(
        profiles_list=[
            {
                "profile_id": "macbook-air-3",
                "core_url": "http://127.0.0.1:8000",
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "saved_at": "2026-07-17T11:00:00+00:00",
                "credential_store_backend": "keychain",
                "legacy_configuration_detected": False,
                "is_default": False,
            }
        ]
    )
    payloads[
        (
            "apps.worker_agent_launch_agent.main",
            "--pretty",
            "--runtime-dir",
            str(Path.home() / ".local/state/personal-ai-os"),
            "start",
            "--profile",
            "macbook-air-3",
        )
    ] = _json_result({"ok": True, "detail": "Started."})
    runner = FlexibleRunner(payloads)
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=runner,
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "online",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    status = await service.get_status()
    result = await service.start()

    assert status.profile is not None
    assert status.profile.profile_id == "macbook-air-3"
    assert result.ok is True
    assert (
        "apps.worker_agent_launch_agent.main",
        "--pretty",
        "--runtime-dir",
        str(Path.home() / ".local/state/personal-ai-os"),
        "start",
        "--profile",
        "macbook-air-3",
    ) in runner.calls


async def test_concurrent_restart_is_rejected(tmp_path: Path) -> None:
    payloads = _build_command_payloads()
    payloads[
        (
            "apps.worker_agent_launch_agent.main",
            "--pretty",
            "--runtime-dir",
            str(Path.home() / ".local/state/personal-ai-os"),
            "restart",
            "--profile",
            "macbook-air-3",
        )
    ] = _json_result({"ok": True, "detail": "Restarted."})
    runner = FlexibleRunner(
        payloads,
        delays={
            (
                "apps.worker_agent_launch_agent.main",
                "--pretty",
                "--runtime-dir",
                str(Path.home() / ".local/state/personal-ai-os"),
                "restart",
                "--profile",
                "macbook-air-3",
            ): 0.1
        },
    )
    service = DesktopBridgeService(
        repo_root=tmp_path,
        command_runner=runner,
        http_client_factory=_http_factory(
            worker_payload={
                "worker_id": "39876d87-417e-4cd1-b595-6d6a6318fe87",
                "display_name": "MacBook-Air-3",
                "state": "online",
                "approved_capabilities": [],
                "effective_capabilities": [],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
                "last_heartbeat_at": (FIXED_NOW - timedelta(seconds=10)).isoformat(),
            }
        ),
        clock=lambda: FIXED_NOW,
    )

    first = asyncio.create_task(service.restart())
    await asyncio.sleep(0.01)
    second = await service.restart()
    first_result = await first

    assert first_result.operation is DesktopLifecycleOperation.RESTART
    assert second.ok is False
    assert second.errors[0].code == "OPERATION_IN_PROGRESS"
