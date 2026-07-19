from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx

from personal_ai_os.worker_agent.desktop_bridge.models import (
    BridgeIssue,
    BridgeIssueSeverity,
    DesktopAggregateStatus,
    DesktopComponentState,
    DesktopCoreStatus,
    DesktopHeartbeatStatus,
    DesktopLaunchAgentStatus,
    DesktopLifecycleOperation,
    DesktopLifecycleResult,
    DesktopMaintenanceReason,
    DesktopOverallState,
    DesktopProfileListItem,
    DesktopProfileSummary,
    DesktopSupervisorProcessInfo,
    DesktopSupervisorStatus,
    DesktopWorkerStatus,
    HeartbeatFreshness,
)
from personal_ai_os.worker_agent.diagnostics.models import DiagnosticCheckResult, DiagnosticSeverity
from personal_ai_os.worker_agent.diagnostics.redaction import redact_public_value, redact_string

_DEFAULT_RUNTIME_DIR = Path.home() / ".local/state/personal-ai-os"
_DEFAULT_COMMAND_TIMEOUT_SECONDS = 5.0
_DEFAULT_HTTP_TIMEOUT_SECONDS = 3.0
_DEFAULT_HEARTBEAT_DEGRADED_AFTER_SECONDS = 45
_DEFAULT_HEARTBEAT_OFFLINE_AFTER_SECONDS = 90
_RECENT_TAIL_LIMIT = 100


@dataclass(frozen=True)
class _ResolvedProfile:
    profile: DesktopProfileSummary | None
    state: DesktopOverallState | None
    issue: BridgeIssue | None = None
    warning: BridgeIssue | None = None


@dataclass(frozen=True)
class _ProfileSummaryRecord:
    item: DesktopProfileListItem
    legacy_configuration_detected: bool


@dataclass(frozen=True)
class _LoadedProfileDetail:
    profile: DesktopProfileSummary
    legacy_configuration_detected: bool


class CommandExecutionResult:
    def __init__(
        self,
        *,
        exit_code: int,
        stdout: str,
        stderr: str,
        timed_out: bool = False,
    ) -> None:
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.timed_out = timed_out


class AsyncCommandRunner:
    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout_seconds: float,
    ) -> CommandExecutionResult:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(),
                timeout=timeout_seconds,
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            return CommandExecutionResult(exit_code=124, stdout="", stderr="", timed_out=True)
        return CommandExecutionResult(
            exit_code=process.returncode or 0,
            stdout=stdout_bytes.decode("utf-8", errors="replace"),
            stderr=stderr_bytes.decode("utf-8", errors="replace"),
        )


class DesktopBridgeService:
    def __init__(
        self,
        *,
        repo_root: Path | None = None,
        runtime_dir: Path | None = None,
        explicit_profile_id: str | None = None,
        command_runner: AsyncCommandRunner | None = None,
        http_client_factory: Callable[[str, str], httpx.AsyncClient] | None = None,
        clock: Callable[[], datetime] | None = None,
        command_timeout_seconds: float = _DEFAULT_COMMAND_TIMEOUT_SECONDS,
        http_timeout_seconds: float = _DEFAULT_HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self._repo_root = (repo_root or Path(__file__).resolve().parents[4]).resolve()
        self._runtime_dir = (runtime_dir or _DEFAULT_RUNTIME_DIR).expanduser()
        self._command_runner = command_runner or AsyncCommandRunner()
        self._http_client_factory = http_client_factory or self._default_http_client_factory
        self._clock = clock or (lambda: datetime.now(UTC))
        self._command_timeout_seconds = command_timeout_seconds
        self._http_timeout_seconds = http_timeout_seconds
        self._explicit_profile_id = explicit_profile_id
        self._lifecycle_lock = asyncio.Lock()

    async def get_status(self) -> DesktopAggregateStatus:
        return await self._collect_status(include_diagnostics=True)

    async def list_profiles(self) -> list[DesktopProfileListItem]:
        return [record.item for record in await self._load_profile_records()]

    async def refresh(self) -> DesktopLifecycleResult:
        status = await self.get_status()
        return DesktopLifecycleResult(
            operation=DesktopLifecycleOperation.REFRESH,
            ok=True,
            detail="Status refreshed.",
            status=status,
        )

    async def run_diagnostics(self) -> DesktopLifecycleResult:
        status = await self._collect_status(include_diagnostics=True)
        return DesktopLifecycleResult(
            operation=DesktopLifecycleOperation.RUN_DIAGNOSTICS,
            ok=True,
            detail="Diagnostics completed.",
            status=status,
        )

    async def start(self) -> DesktopLifecycleResult:
        return await self._run_lifecycle_operation(DesktopLifecycleOperation.START)

    async def stop(self) -> DesktopLifecycleResult:
        return await self._run_lifecycle_operation(DesktopLifecycleOperation.STOP)

    async def restart(self) -> DesktopLifecycleResult:
        return await self._run_lifecycle_operation(DesktopLifecycleOperation.RESTART)

    async def _run_lifecycle_operation(
        self,
        operation: DesktopLifecycleOperation,
    ) -> DesktopLifecycleResult:
        if self._lifecycle_lock.locked():
            return DesktopLifecycleResult(
                operation=operation,
                ok=False,
                detail="Another lifecycle operation is already in progress.",
                errors=[
                    BridgeIssue(
                        component="lifecycle",
                        code="OPERATION_IN_PROGRESS",
                        message="Another lifecycle operation is already in progress.",
                        severity=BridgeIssueSeverity.ERROR,
                    )
                ],
            )
        async with self._lifecycle_lock:
            launch_payload = await self._load_launch_agent_status_payload()
            resolution = await self._resolve_profile(launch_payload=launch_payload)
            if resolution.profile is None:
                status = await self._build_unresolved_profile_status(
                    resolution=resolution,
                    launch_payload=launch_payload,
                )
                error_code = (
                    resolution.issue.code if resolution.issue is not None else "PAIRING_REQUIRED"
                )
                return DesktopLifecycleResult(
                    operation=operation,
                    ok=False,
                    detail=(
                        "Profile selection is required before lifecycle operations can run."
                        if resolution.state is DesktopOverallState.PROFILE_SELECTION_REQUIRED
                        else "Pairing required before lifecycle operations can run."
                    ),
                    status=status,
                    errors=[issue for issue in [resolution.issue] if issue is not None]
                    or [
                        BridgeIssue(
                            component="profile",
                            code=error_code,
                            message=(
                                status.core.error_message
                                or "No active worker profile is configured."
                            ),
                            severity=BridgeIssueSeverity.ERROR,
                        )
                    ],
                )
            command_result = await self._run_cli_command(
                module="apps.worker_agent_launch_agent.main",
                args=[operation.value, "--profile", resolution.profile.profile_id],
            )
            command_payload = self._as_dict(command_result)
            status = await self._collect_status(include_diagnostics=False)
            issues = list(status.errors)
            return DesktopLifecycleResult(
                operation=operation,
                ok=command_payload.get("ok", False) is True,
                detail=str(command_payload.get("detail", f"{operation.value} completed.")),
                status=status,
                errors=issues,
            )

    async def _collect_status(self, *, include_diagnostics: bool) -> DesktopAggregateStatus:
        launch_payload = await self._load_launch_agent_status_payload()
        resolution = await self._resolve_profile(launch_payload=launch_payload)
        if resolution.profile is None:
            return await self._build_unresolved_profile_status(
                resolution=resolution,
                launch_payload=launch_payload,
            )

        profile = resolution.profile

        diagnostics_task = (
            asyncio.create_task(self._run_diagnostics_snapshot(profile))
            if include_diagnostics
            else None
        )
        launch_task = asyncio.create_task(self._parse_launch_agent_status(launch_payload))
        supervisor_task = asyncio.create_task(self._load_supervisor_status())
        core_task = asyncio.create_task(self._load_core_status(profile))
        worker_task = asyncio.create_task(self._load_worker_status(profile))

        diagnostics = await diagnostics_task if diagnostics_task is not None else ([], [])
        launch_agent, launch_issues = await launch_task
        supervisor, supervisor_issues = await supervisor_task
        core, core_issues = await core_task
        worker, worker_issues = await worker_task
        diagnostic_items, diagnostics_issues = diagnostics

        all_issues = (
            launch_issues + supervisor_issues + core_issues + worker_issues + diagnostics_issues
        )
        if resolution.warning is not None:
            all_issues.append(resolution.warning)
        warnings = [issue for issue in all_issues if issue.severity is BridgeIssueSeverity.WARNING]
        errors = [issue for issue in all_issues if issue.severity is BridgeIssueSeverity.ERROR]
        overall_state = self._derive_overall_state(
            launch_agent=launch_agent,
            supervisor=supervisor,
            worker=worker,
            core=core,
            has_errors=bool(errors),
        )
        return DesktopAggregateStatus(
            overall_state=overall_state,
            maintenance_reason=self._derive_maintenance_reason(worker=worker),
            profile=profile,
            launch_agent=launch_agent,
            supervisor=supervisor,
            worker=worker,
            core=core,
            diagnostics=diagnostic_items,
            errors=errors,
            warnings=warnings,
            generated_at=self._clock(),
        )

    async def _build_unresolved_profile_status(
        self,
        *,
        resolution: _ResolvedProfile,
        launch_payload: object,
    ) -> DesktopAggregateStatus:
        launch_agent, launch_issues = await self._parse_launch_agent_status(launch_payload)
        now = self._clock()
        issue = resolution.issue or BridgeIssue(
            component="profile",
            code="PAIRING_REQUIRED",
            message="No active worker profile is configured.",
            severity=BridgeIssueSeverity.ERROR,
        )
        warning_issues = [
            issue for issue in launch_issues if issue.severity is BridgeIssueSeverity.WARNING
        ]
        error_issues = [
            issue for issue in launch_issues if issue.severity is BridgeIssueSeverity.ERROR
        ]
        state = resolution.state or DesktopOverallState.PAIRING_REQUIRED
        component_state = (
            DesktopComponentState.PROFILE_SELECTION_REQUIRED
            if state is DesktopOverallState.PROFILE_SELECTION_REQUIRED
            else DesktopComponentState.PAIRING_REQUIRED
        )
        core_message = issue.message
        return DesktopAggregateStatus(
            overall_state=state,
            launch_agent=launch_agent,
            supervisor=DesktopSupervisorStatus(state=component_state),
            worker=DesktopWorkerStatus(state=component_state),
            core=DesktopCoreStatus(
                state=component_state,
                checked_at=now.isoformat(),
                checked_url="",
                error_code=issue.code,
                error_message=core_message,
            ),
            errors=[issue, *error_issues],
            warnings=warning_issues
            + ([resolution.warning] if resolution.warning is not None else []),
            generated_at=now,
        )

    async def _resolve_profile(self, *, launch_payload: object) -> _ResolvedProfile:
        if self._explicit_profile_id is not None:
            explicit_profile = await self._load_profile_detail(self._explicit_profile_id)
            if explicit_profile is None:
                return _ResolvedProfile(
                    profile=None,
                    state=DesktopOverallState.PAIRING_REQUIRED,
                    issue=BridgeIssue(
                        component="profile",
                        code="PROFILE_NOT_FOUND",
                        message="Requested worker profile was not found.",
                        severity=BridgeIssueSeverity.ERROR,
                    ),
                )
            return _ResolvedProfile(
                profile=explicit_profile.profile,
                state=None,
                warning=self._legacy_profile_warning(
                    explicit_profile.legacy_configuration_detected
                    or self._profile_record_has_legacy_flag(
                        self._explicit_profile_id,
                        profiles=[],
                    )
                ),
            )

        profiles = await self._load_profile_records()
        launch_selected_profile_id = self._extract_launch_selected_profile_id(launch_payload)
        if launch_selected_profile_id is not None:
            selected_profile = await self._load_profile_detail(launch_selected_profile_id)
            if selected_profile is not None:
                return _ResolvedProfile(
                    profile=selected_profile.profile,
                    state=None,
                    warning=self._legacy_profile_warning(
                        selected_profile.legacy_configuration_detected
                        or self._profile_record_has_legacy_flag(
                            launch_selected_profile_id,
                            profiles=profiles,
                        )
                    ),
                )

        default_profile = next((record for record in profiles if record.item.is_default), None)
        if default_profile is not None:
            selected_profile = await self._load_profile_detail(default_profile.item.profile_id)
            if selected_profile is not None:
                return _ResolvedProfile(
                    profile=selected_profile.profile,
                    state=None,
                    warning=self._legacy_profile_warning(
                        selected_profile.legacy_configuration_detected
                        or default_profile.legacy_configuration_detected
                    ),
                )

        if len(profiles) == 1:
            selected_profile = await self._load_profile_detail(profiles[0].item.profile_id)
            if selected_profile is not None:
                await self._persist_default_profile(selected_profile.profile.profile_id)
                return _ResolvedProfile(
                    profile=selected_profile.profile,
                    state=None,
                    warning=self._legacy_profile_warning(
                        selected_profile.legacy_configuration_detected
                        or profiles[0].legacy_configuration_detected
                    ),
                )

        if len(profiles) > 1:
            return _ResolvedProfile(
                profile=None,
                state=DesktopOverallState.PROFILE_SELECTION_REQUIRED,
                issue=BridgeIssue(
                    component="profile",
                    code="PROFILE_SELECTION_REQUIRED",
                    message="Multiple worker profiles exist and no active profile is selected.",
                    severity=BridgeIssueSeverity.ERROR,
                ),
            )

        return _ResolvedProfile(
            profile=None,
            state=DesktopOverallState.PAIRING_REQUIRED,
            issue=BridgeIssue(
                component="profile",
                code="PAIRING_REQUIRED",
                message="No valid saved worker profile exists.",
                severity=BridgeIssueSeverity.ERROR,
            ),
        )

    async def _load_profile_records(self) -> list[_ProfileSummaryRecord]:
        result = await self._run_cli_command(
            module="apps.worker_agent_profiles.main",
            args=["list"],
        )
        if not isinstance(result, list):
            return []
        records: list[_ProfileSummaryRecord] = []
        for item in result:
            if not isinstance(item, dict):
                continue
            record = DesktopProfileListItem(
                profile_id=str(item["profile_id"]),
                display_name=self._maybe_str(item.get("display_name")),
                worker_id=str(item["worker_id"]),
                core_url=str(item["core_url"]),
                is_default=bool(item.get("is_default", False)),
                saved_at=str(item["saved_at"]),
                credential_store_backend=str(item["credential_store_backend"]),
            )
            records.append(
                _ProfileSummaryRecord(
                    item=record,
                    legacy_configuration_detected=bool(
                        item.get("legacy_configuration_detected", False)
                    ),
                )
            )
        return records

    async def _load_profile_detail(self, profile_id: str) -> _LoadedProfileDetail | None:
        detail = await self._run_cli_command(
            module="apps.worker_agent_profiles.main",
            args=["show", profile_id],
        )
        if not isinstance(detail, dict) or self._is_error_payload(detail):
            return None
        return _LoadedProfileDetail(
            profile=DesktopProfileSummary(
                profile_id=str(detail["profile_id"]),
                display_name=self._maybe_str(detail.get("display_name")),
                core_url=str(detail["core_url"]),
                worker_id=str(detail["worker_id"]),
                credential_store_backend=str(detail["credential_store_backend"]),
                agent_version=self._maybe_str(detail.get("agent_version")),
                saved_at=str(detail["saved_at"]),
                runtime_configuration=self._redact_mapping(detail.get("runtime_configuration")),
            ),
            legacy_configuration_detected=bool(detail.get("legacy_configuration_detected", False)),
        )

    async def _load_launch_agent_status_payload(self) -> object:
        return await self._run_cli_command(
            module="apps.worker_agent_launch_agent.main",
            args=["status"],
        )

    async def _parse_launch_agent_status(
        self,
        payload: object,
    ) -> tuple[DesktopLaunchAgentStatus, list[BridgeIssue]]:
        issues: list[BridgeIssue] = []
        if self._is_error_payload(payload):
            error_payload = self._as_dict(payload)
            error_code = str(error_payload["code"])
            issues.append(
                BridgeIssue(
                    component="launch_agent",
                    code=error_code,
                    message=str(error_payload.get("message", "LaunchAgent status unavailable.")),
                    severity=BridgeIssueSeverity.ERROR,
                )
            )
            return (
                DesktopLaunchAgentStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    loaded=False,
                    error_code=error_code,
                    error_message=str(
                        error_payload.get("message", "LaunchAgent status unavailable.")
                    ),
                ),
                issues,
            )
        payload_dict = dict(payload) if isinstance(payload, dict) else {}
        runtime_state = str(payload_dict.get("runtime_state", "unavailable"))
        mapped_state = {
            "running": DesktopComponentState.RUNNING,
            "degraded": DesktopComponentState.DEGRADED,
            "loaded_stopped": DesktopComponentState.STOPPED,
            "installed_not_loaded": DesktopComponentState.STOPPED,
            "not_installed": DesktopComponentState.STOPPED,
            "invalid_configuration": DesktopComponentState.DEGRADED,
            "permission_error": DesktopComponentState.DEGRADED,
            "unavailable": DesktopComponentState.UNAVAILABLE,
        }.get(runtime_state, DesktopComponentState.UNAVAILABLE)
        if mapped_state in {DesktopComponentState.DEGRADED, DesktopComponentState.UNAVAILABLE}:
            issues.append(
                BridgeIssue(
                    component="launch_agent",
                    code=f"LAUNCH_AGENT_{runtime_state.upper()}",
                    message="LaunchAgent is not fully healthy.",
                    severity=BridgeIssueSeverity.WARNING,
                )
            )
        return (
            DesktopLaunchAgentStatus(
                state=mapped_state,
                loaded=bool(payload_dict.get("loaded", False)),
                selected_profile_id=self._maybe_str(payload_dict.get("selected_profile_id")),
                supervisor_pid=self._maybe_int(payload_dict.get("supervisor_pid")),
                config_version=self._maybe_int(payload_dict.get("config_version")),
                validation_errors=[
                    redact_string(str(item), home_directory=Path.home())
                    for item in payload_dict.get("last_validation_errors", [])
                ][:_RECENT_TAIL_LIMIT],
            ),
            issues,
        )

    async def _persist_default_profile(self, profile_id: str) -> None:
        payload = await self._run_cli_command(
            module="apps.worker_agent_profiles.main",
            args=["set-default", profile_id],
        )
        if self._is_error_payload(payload):
            return

    def _extract_launch_selected_profile_id(self, payload: object) -> str | None:
        if self._is_error_payload(payload):
            return None
        if not isinstance(payload, dict):
            return None
        return self._maybe_str(payload.get("selected_profile_id"))

    def _legacy_profile_warning(self, legacy_detected: bool) -> BridgeIssue | None:
        if not legacy_detected:
            return None
        return BridgeIssue(
            component="profile",
            code="LEGACY_CONFIGURATION_DETECTED",
            message=(
                "Legacy worker configuration was detected. Stored profiles remain usable, "
                "but review and migrate any plaintext legacy environment file manually."
            ),
            severity=BridgeIssueSeverity.WARNING,
        )

    def _profile_record_has_legacy_flag(
        self,
        profile_id: str,
        *,
        profiles: list[_ProfileSummaryRecord],
    ) -> bool:
        return any(
            record.item.profile_id == profile_id and record.legacy_configuration_detected
            for record in profiles
        )

    async def _load_supervisor_status(
        self,
    ) -> tuple[DesktopSupervisorStatus, list[BridgeIssue]]:
        payload = await self._run_cli_command(
            module="apps.worker_agent_supervisor.main",
            args=["status"],
        )
        issues: list[BridgeIssue] = []
        if self._is_error_payload(payload):
            error_payload = self._as_dict(payload)
            error_code = str(error_payload["code"])
            severity = (
                BridgeIssueSeverity.WARNING
                if error_code == "IPC_PROTOCOL_ERROR"
                else BridgeIssueSeverity.ERROR
            )
            issues.append(
                BridgeIssue(
                    component="supervisor",
                    code=error_code,
                    message=str(error_payload.get("message", "Supervisor status unavailable.")),
                    severity=severity,
                )
            )
            return (
                DesktopSupervisorStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    error_code=error_code,
                    error_message=str(
                        error_payload.get("message", "Supervisor status unavailable.")
                    ),
                ),
                issues,
            )
        if isinstance(payload, dict) and payload.get("error") and payload.get("ok") is False:
            error = self._as_dict(payload["error"])
            result = self._as_dict(payload.get("result") or {})
            error_code = str(error.get("code", "SUPERVISOR_UNAVAILABLE"))
            severity = (
                BridgeIssueSeverity.WARNING
                if error_code == "IPC_PROTOCOL_ERROR"
                else BridgeIssueSeverity.ERROR
            )
            issues.append(
                BridgeIssue(
                    component="supervisor",
                    code=error_code,
                    message=str(error.get("message", "Supervisor status unavailable.")),
                    severity=severity,
                )
            )
            if result.get("state") == "stopped":
                return (DesktopSupervisorStatus(state=DesktopComponentState.STOPPED), issues)
            return (
                DesktopSupervisorStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    error_code=error_code,
                    error_message=str(error.get("message", "Supervisor status unavailable.")),
                ),
                issues,
            )
        result_obj: object
        if isinstance(payload, dict) and "result" in payload:
            result_obj = payload.get("result")
        else:
            result_obj = payload
        result_dict = self._as_dict(result_obj)
        state_value = str(result_dict.get("state", "stopped"))
        mapped_state = {
            "running": DesktopComponentState.RUNNING,
            "starting": DesktopComponentState.RUNNING,
            "restarting": DesktopComponentState.DEGRADED,
            "backoff": DesktopComponentState.DEGRADED,
            "crashed": DesktopComponentState.DEGRADED,
            "failed": DesktopComponentState.DEGRADED,
            "disabled": DesktopComponentState.DEGRADED,
            "stopping": DesktopComponentState.STOPPED,
            "stopped": DesktopComponentState.STOPPED,
        }.get(state_value, DesktopComponentState.UNAVAILABLE)
        last_error_code = self._maybe_str(result_dict.get("last_error_code"))
        if mapped_state is DesktopComponentState.DEGRADED or last_error_code:
            issues.append(
                BridgeIssue(
                    component="supervisor",
                    code=last_error_code or f"SUPERVISOR_{state_value.upper()}",
                    message="Supervisor is not fully healthy.",
                    severity=BridgeIssueSeverity.WARNING,
                )
            )
        process_dict = self._as_dict(result_dict.get("process") or {})
        return (
            DesktopSupervisorStatus(
                state=mapped_state,
                selected_profile_id=self._maybe_str(result_dict.get("selected_profile_id")),
                worker_id=self._maybe_str(result_dict.get("worker_id")),
                process=DesktopSupervisorProcessInfo(
                    pid=self._maybe_int(process_dict.get("pid")),
                    started_at=self._maybe_str(process_dict.get("started_at")),
                    last_exit_at=self._maybe_str(process_dict.get("last_exit_at")),
                    last_exit_code=self._maybe_int(process_dict.get("last_exit_code")),
                    agent_version=self._maybe_str(process_dict.get("agent_version")),
                    restart_count=self._coerce_int(result_dict.get("restart_count")) or 0,
                    next_restart_at=self._maybe_str(result_dict.get("next_restart_at")),
                ),
                last_error_code=last_error_code,
                recent_events=self._redact_sequence(result_dict.get("recent_events")),
                recent_logs=self._redact_sequence(result_dict.get("recent_logs")),
            ),
            issues,
        )

    async def _load_core_status(
        self,
        profile: DesktopProfileSummary,
    ) -> tuple[DesktopCoreStatus, list[BridgeIssue]]:
        checked_at = self._clock()
        issues: list[BridgeIssue] = []
        try:
            async with self._http_client_factory(profile.core_url, "") as client:
                response = await client.get("/health/ready")
                response.raise_for_status()
        except TimeoutError:
            issues.append(
                BridgeIssue(
                    component="core",
                    code="CORE_TIMEOUT",
                    message="Core health check timed out.",
                    severity=BridgeIssueSeverity.ERROR,
                )
            )
            return (
                DesktopCoreStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    checked_at=checked_at.isoformat(),
                    checked_url=f"{profile.core_url}/health/ready",
                    error_code="CORE_TIMEOUT",
                    error_message="Core health check timed out.",
                ),
                issues,
            )
        except httpx.HTTPError as exc:
            issues.append(
                BridgeIssue(
                    component="core",
                    code="CORE_UNREACHABLE",
                    message="Core health endpoint is unreachable.",
                    severity=BridgeIssueSeverity.ERROR,
                )
            )
            return (
                DesktopCoreStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    checked_at=checked_at.isoformat(),
                    checked_url=f"{profile.core_url}/health/ready",
                    error_code="CORE_UNREACHABLE",
                    error_message=str(exc),
                ),
                issues,
            )
        return (
            DesktopCoreStatus(
                state=DesktopComponentState.CONNECTED,
                checked_at=checked_at.isoformat(),
                checked_url=f"{profile.core_url}/health/ready",
            ),
            issues,
        )

    async def _load_worker_status(
        self,
        profile: DesktopProfileSummary,
    ) -> tuple[DesktopWorkerStatus, list[BridgeIssue]]:
        issues: list[BridgeIssue] = []
        token_result = await self._run_cli_command(
            module="apps.worker_agent_profiles.main",
            args=["check-launch", profile.profile_id],
        )
        environment = (
            token_result.get("redacted_environment", {}) if isinstance(token_result, dict) else {}
        )
        credential = None
        if isinstance(environment, dict):
            credential = None
        try:
            launch = await self._load_runtime_launch_configuration(profile.profile_id)
            credential = launch.get("WORKER_BEARER_TOKEN")
        except ValueError:
            credential = None
        if not credential:
            issues.append(
                BridgeIssue(
                    component="worker",
                    code="WORKER_CREDENTIAL_MISSING",
                    message="Worker credential is not available for core status checks.",
                    severity=BridgeIssueSeverity.ERROR,
                )
            )
            return (
                DesktopWorkerStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    worker_id=profile.worker_id,
                    error_code="WORKER_CREDENTIAL_MISSING",
                    error_message="Worker credential is not available for core status checks.",
                ),
                issues,
            )
        try:
            async with self._http_client_factory(profile.core_url, credential) as client:
                response = await client.get("/api/v1/workers/me")
                response.raise_for_status()
                payload = response.json()
        except TimeoutError:
            issues.append(
                BridgeIssue(
                    component="worker",
                    code="WORKER_STATUS_TIMEOUT",
                    message="Worker status request timed out.",
                    severity=BridgeIssueSeverity.ERROR,
                )
            )
            return (
                DesktopWorkerStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    worker_id=profile.worker_id,
                    error_code="WORKER_STATUS_TIMEOUT",
                    error_message="Worker status request timed out.",
                ),
                issues,
            )
        except httpx.HTTPError as exc:
            issues.append(
                BridgeIssue(
                    component="worker",
                    code="WORKER_STATUS_UNAVAILABLE",
                    message="Worker status could not be loaded from core.",
                    severity=BridgeIssueSeverity.ERROR,
                )
            )
            return (
                DesktopWorkerStatus(
                    state=DesktopComponentState.UNAVAILABLE,
                    worker_id=profile.worker_id,
                    error_code="WORKER_STATUS_UNAVAILABLE",
                    error_message=str(exc),
                ),
                issues,
            )

        last_heartbeat_at = self._maybe_str(payload.get("last_heartbeat_at"))
        heartbeat = self._build_heartbeat_status(
            last_heartbeat_at=last_heartbeat_at,
            runtime_configuration=profile.runtime_configuration,
        )
        state_value = str(payload.get("state", "offline"))
        mapped_state = {
            "online": DesktopComponentState.ONLINE,
            "busy": DesktopComponentState.BUSY,
            "draining": DesktopComponentState.DRAINING,
            "degraded": DesktopComponentState.DEGRADED,
            "offline": DesktopComponentState.OFFLINE,
            "pending_approval": DesktopComponentState.PAIRING_REQUIRED,
            "disabled": DesktopComponentState.UNAVAILABLE,
            "revoked": DesktopComponentState.UNAVAILABLE,
        }.get(state_value, DesktopComponentState.UNAVAILABLE)
        if heartbeat.freshness is HeartbeatFreshness.STALE or mapped_state in {
            DesktopComponentState.DEGRADED,
            DesktopComponentState.UNAVAILABLE,
        }:
            issues.append(
                BridgeIssue(
                    component="worker",
                    code="WORKER_DEGRADED",
                    message="Worker heartbeat or state is degraded.",
                    severity=BridgeIssueSeverity.WARNING,
                )
            )
        return (
            DesktopWorkerStatus(
                state=mapped_state,
                worker_id=self._maybe_str(payload.get("worker_id")),
                display_name=self._maybe_str(payload.get("display_name")),
                approved_capabilities=[
                    str(item) for item in payload.get("approved_capabilities", [])
                ],
                effective_capabilities=[
                    str(item) for item in payload.get("effective_capabilities", [])
                ],
                allowed_job_types=[str(item) for item in payload.get("allowed_job_types", [])],
                max_concurrent_jobs=self._maybe_int(payload.get("max_concurrent_jobs")),
                last_heartbeat_at=last_heartbeat_at,
                heartbeat=heartbeat,
            ),
            issues,
        )

    async def _run_diagnostics_snapshot(
        self,
        profile: DesktopProfileSummary,
    ) -> tuple[list[DiagnosticCheckResult], list[BridgeIssue]]:
        payload = await self._run_cli_command(
            module="apps.worker_agent_diagnostics.main",
            args=[
                "--core-url",
                profile.core_url,
                "--local-development",
                *self._diagnostic_sandbox_args(profile),
            ],
        )
        if not isinstance(payload, dict):
            return [], []
        diagnostics = [
            DiagnosticCheckResult.model_validate(item) for item in payload.get("diagnostics", [])
        ]
        issues = [
            BridgeIssue(
                component="diagnostics",
                code=f"DIAGNOSTIC_{item.check_id.upper()}",
                message=item.short_summary,
                severity=(
                    BridgeIssueSeverity.WARNING
                    if item.severity in {DiagnosticSeverity.WARNING, DiagnosticSeverity.ERROR}
                    else BridgeIssueSeverity.ERROR
                ),
            )
            for item in diagnostics
            if item.severity
            in {
                DiagnosticSeverity.WARNING,
                DiagnosticSeverity.ERROR,
                DiagnosticSeverity.BLOCKING,
            }
        ]
        return diagnostics, issues

    async def _run_cli_command(self, *, module: str, args: list[str]) -> object:
        argv = [
            str(self._resolve_interpreter_path()),
            "-m",
            module,
            "--pretty",
            *self._runtime_dir_args(module),
            *args,
        ]
        result = await self._command_runner.run(
            argv,
            cwd=self._repo_root,
            timeout_seconds=self._command_timeout_seconds,
        )
        if result.timed_out:
            return {
                "code": "COMMAND_TIMEOUT",
                "message": (f"{module} timed out after {self._command_timeout_seconds} seconds"),
            }
        raw_output = result.stdout.strip() or result.stderr.strip()
        if not raw_output:
            return {}
        try:
            parsed = json.loads(raw_output)
        except json.JSONDecodeError:
            return {
                "code": "MALFORMED_COMMAND_RESPONSE",
                "message": f"{module} returned malformed output",
            }
        return redact_public_value(parsed, home_directory=Path.home())

    async def _load_runtime_launch_configuration(self, profile_id: str) -> dict[str, str]:
        argv = [
            str(self._resolve_interpreter_path()),
            "-c",
            (
                "import json; "
                "from personal_ai_os.worker_agent.pairing import KeychainCredentialStore; "
                "from personal_ai_os.worker_agent.pairing.probes import CommandRunner; "
                "from personal_ai_os.worker_agent.profiles import WorkerProfileManager; "
                "m=WorkerProfileManager("
                "credential_store=KeychainCredentialStore(command_runner=CommandRunner()), "
                "parent_environment={}"
                "); "
                f"launch=m.build_runtime_launch_configuration({profile_id!r}); "
                "print(json.dumps(launch.private_subprocess_environment))"
            ),
        ]
        result = await self._command_runner.run(
            argv,
            cwd=self._repo_root,
            timeout_seconds=self._command_timeout_seconds,
        )
        if result.timed_out:
            raise ValueError("runtime launch configuration timed out")
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict):
            raise ValueError("runtime launch configuration payload was not a dict")
        return {str(key): str(value) for key, value in payload.items()}

    def _resolve_interpreter_path(self) -> Path:
        candidate = self._repo_root / ".venv/bin/python"
        if candidate.exists():
            return candidate
        current = Path(sys.executable)
        return current

    def _runtime_dir_args(self, module: str) -> list[str]:
        if module in {
            "apps.worker_agent_launch_agent.main",
            "apps.worker_agent_supervisor.main",
        }:
            return ["--runtime-dir", str(self._runtime_dir)]
        return []

    def _default_http_client_factory(self, base_url: str, credential: str) -> httpx.AsyncClient:
        headers = {} if not credential else {"Authorization": f"Bearer {credential}"}
        return httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=httpx.Timeout(self._http_timeout_seconds),
        )

    def _build_heartbeat_status(
        self,
        *,
        last_heartbeat_at: str | None,
        runtime_configuration: dict[str, object],
    ) -> DesktopHeartbeatStatus:
        if last_heartbeat_at is None:
            return DesktopHeartbeatStatus()
        observed_at = datetime.fromisoformat(last_heartbeat_at)
        age_seconds = int((self._clock() - observed_at).total_seconds())
        degraded_after = (
            self._coerce_int(
                runtime_configuration.get(
                    "worker_heartbeat_interval_seconds",
                    _DEFAULT_HEARTBEAT_DEGRADED_AFTER_SECONDS // 3,
                )
            )
            or (_DEFAULT_HEARTBEAT_DEGRADED_AFTER_SECONDS // 3)
        ) * 3
        offline_after = max(degraded_after * 2, _DEFAULT_HEARTBEAT_OFFLINE_AFTER_SECONDS)
        freshness = (
            HeartbeatFreshness.FRESH if age_seconds <= degraded_after else HeartbeatFreshness.STALE
        )
        if age_seconds > offline_after:
            freshness = HeartbeatFreshness.STALE
        return DesktopHeartbeatStatus(
            last_successful_heartbeat_at=last_heartbeat_at,
            age_seconds=max(age_seconds, 0),
            freshness=freshness,
        )

    def _derive_overall_state(
        self,
        *,
        launch_agent: DesktopLaunchAgentStatus,
        supervisor: DesktopSupervisorStatus,
        worker: DesktopWorkerStatus,
        core: DesktopCoreStatus,
        has_errors: bool,
    ) -> DesktopOverallState:
        if core.state is DesktopComponentState.UNAVAILABLE and worker.state in {
            DesktopComponentState.UNAVAILABLE,
            DesktopComponentState.OFFLINE,
        }:
            return DesktopOverallState.UNREACHABLE
        if worker.state is DesktopComponentState.DRAINING:
            return DesktopOverallState.MAINTENANCE
        if launch_agent.state is DesktopComponentState.STOPPED:
            return DesktopOverallState.STOPPED
        if worker.state is DesktopComponentState.BUSY:
            return DesktopOverallState.BUSY
        if has_errors or launch_agent.state is DesktopComponentState.DEGRADED:
            return DesktopOverallState.DEGRADED
        if supervisor.state is DesktopComponentState.UNAVAILABLE:
            return DesktopOverallState.DEGRADED
        if (
            launch_agent.state is DesktopComponentState.RUNNING
            and worker.state is DesktopComponentState.ONLINE
            and worker.heartbeat.freshness is HeartbeatFreshness.FRESH
            and core.state is DesktopComponentState.CONNECTED
        ):
            return DesktopOverallState.HEALTHY
        return DesktopOverallState.DEGRADED

    def _derive_maintenance_reason(
        self,
        *,
        worker: DesktopWorkerStatus,
    ) -> DesktopMaintenanceReason | None:
        if worker.state is DesktopComponentState.DRAINING:
            return DesktopMaintenanceReason.DRAINING
        return None

    def _diagnostic_sandbox_args(self, profile: DesktopProfileSummary) -> list[str]:
        sandbox_image_reference = profile.runtime_configuration.get("sandbox_image_reference")
        if sandbox_image_reference is None:
            return []
        return ["--sandbox-image-reference", str(sandbox_image_reference)]

    def _redact_sequence(self, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [
            redact_string(str(item), home_directory=Path.home())
            for item in value[:_RECENT_TAIL_LIMIT]
        ]

    def _redact_mapping(self, value: object) -> dict[str, object]:
        if not isinstance(value, dict):
            return {}
        return {
            str(key): redact_public_value(item, home_directory=Path.home())
            for key, item in value.items()
        }

    def _is_error_payload(self, payload: object) -> bool:
        return isinstance(payload, dict) and "code" in payload and "message" in payload

    def _maybe_str(self, value: object) -> str | None:
        if value is None:
            return None
        return str(value)

    def _maybe_int(self, value: object) -> int | None:
        if value is None:
            return None
        return self._coerce_int(value)

    def _coerce_int(self, value: object) -> int | None:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if isinstance(value, str):
            return int(value)
        return None

    def _as_dict(self, value: object) -> dict[str, object]:
        if not isinstance(value, dict):
            return {}
        return cast(dict[str, object], value)
