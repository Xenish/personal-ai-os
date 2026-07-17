from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from personal_ai_os.worker_agent.pairing.errors import PairingAgentError, PairingErrorCode
from personal_ai_os.worker_agent.pairing.models import StoredWorkerIdentity
from personal_ai_os.worker_agent.pairing.store import WorkerCredentialStore
from personal_ai_os.worker_agent.profiles.errors import (
    WorkerProfileError,
    WorkerProfileErrorCode,
)
from personal_ai_os.worker_agent.profiles.models import (
    LegacyConfigFileType,
    LegacyEnvConfigurationStatus,
    ProfileResetResult,
    ProfileStoreHealth,
    RuntimeLaunchConfiguration,
    StoredWorkerProfile,
    WorkerProfileId,
    WorkerProfileSummary,
    WorkerRuntimeConfiguration,
)

_DEFAULT_ALLOWED_ENVIRONMENT_KEYS = (
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "PYTHONPATH",
    "VIRTUAL_ENV",
)
_PROTECTED_RUNTIME_ENVIRONMENT_KEYS = {
    "CORE_API_BASE_URL",
    "WORKER_ID",
    "WORKER_BEARER_TOKEN",
}
_RUNTIME_CONFIGURATION_ENVIRONMENT_ALIASES = {
    "sandbox_image_reference": "SANDBOX_IMAGE_REFERENCE",
    "sandbox_workspace_root": "SANDBOX_WORKSPACE_ROOT",
    "worker_heartbeat_interval_seconds": "WORKER_HEARTBEAT_INTERVAL_SECONDS",
    "worker_claim_min_interval_seconds": "WORKER_CLAIM_MIN_INTERVAL_SECONDS",
    "worker_claim_max_interval_seconds": "WORKER_CLAIM_MAX_INTERVAL_SECONDS",
    "job_lease_seconds": "JOB_LEASE_SECONDS",
    "job_lease_renew_interval_seconds": "JOB_LEASE_RENEW_INTERVAL_SECONDS",
}
_LEGACY_ENVIRONMENT_RELATIVE_PATH = Path(".config/personal-ai-os/m5-staging-worker.env")
_PROFILE_METADATA_RELATIVE_PATH = Path(".config/personal-ai-os/worker-agent-profiles-v1c.json")
_DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS = 15


@dataclass(frozen=True, slots=True)
class _ProfileMetadata:
    default_profile_id: str | None
    runtime_configurations: dict[str, WorkerRuntimeConfiguration]


class WorkerProfileManager:
    def __init__(
        self,
        *,
        credential_store: WorkerCredentialStore,
        parent_environment: dict[str, str] | None = None,
        home_directory: Path | None = None,
        metadata_path: Path | None = None,
        legacy_env_path: Path | None = None,
        runtime_cwd: Path | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._credential_store = credential_store
        self._parent_environment = dict(parent_environment or {})
        self._home_directory = (home_directory or Path.home()).expanduser()
        self._metadata_path = (
            metadata_path or self._home_directory / _PROFILE_METADATA_RELATIVE_PATH
        )
        self._legacy_env_path = (
            legacy_env_path or self._home_directory / _LEGACY_ENVIRONMENT_RELATIVE_PATH
        )
        self._runtime_cwd = runtime_cwd or Path(__file__).resolve().parents[4]
        self._now_provider = now_provider or (lambda: datetime.now(UTC))

    def list_profiles(self) -> list[WorkerProfileSummary]:
        metadata = self._load_metadata()
        legacy_detected = self.detect_legacy_env_configuration().detected
        summaries = [
            self._build_profile_summary(
                self._load_identity(profile_id),
                is_default=profile_id == metadata.default_profile_id,
                legacy_detected=legacy_detected,
            )
            for profile_id in self._list_profile_ids()
        ]
        return sorted(summaries, key=lambda item: item.profile_id)

    def get_profile_summary(self, profile_id: WorkerProfileId) -> WorkerProfileSummary:
        normalized_profile_id = self._normalize_profile_id(profile_id)
        metadata = self._load_metadata()
        return self._build_profile_summary(
            self._load_identity(normalized_profile_id),
            is_default=normalized_profile_id == metadata.default_profile_id,
            legacy_detected=self.detect_legacy_env_configuration().detected,
        )

    def get_profile(self, profile_id: WorkerProfileId) -> StoredWorkerProfile:
        normalized_profile_id = self._normalize_profile_id(profile_id)
        return self._build_stored_profile(normalized_profile_id)

    def get_default_profile(self) -> StoredWorkerProfile:
        metadata = self._load_metadata()
        default_profile_id = metadata.default_profile_id
        if default_profile_id is None:
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.DEFAULT_PROFILE_NOT_SET,
                message="default worker profile is not set",
            )
        return self._build_stored_profile(default_profile_id, metadata=metadata)

    def set_default_profile(self, profile_id: WorkerProfileId) -> StoredWorkerProfile:
        normalized_profile_id = self._normalize_profile_id(profile_id)
        self._load_identity(normalized_profile_id)
        metadata = self._load_metadata()
        updated_metadata = _ProfileMetadata(
            default_profile_id=normalized_profile_id,
            runtime_configurations=metadata.runtime_configurations,
        )
        self._write_metadata(updated_metadata)
        return self._build_stored_profile(normalized_profile_id, metadata=updated_metadata)

    def set_runtime_configuration(
        self,
        profile_id: WorkerProfileId,
        runtime_configuration: WorkerRuntimeConfiguration,
    ) -> StoredWorkerProfile:
        normalized_profile_id = self._normalize_profile_id(profile_id)
        self._load_identity(normalized_profile_id)
        metadata = self._load_metadata()
        runtime_configurations = dict(metadata.runtime_configurations)
        runtime_configurations[normalized_profile_id] = runtime_configuration
        updated_metadata = _ProfileMetadata(
            default_profile_id=metadata.default_profile_id,
            runtime_configurations=runtime_configurations,
        )
        self._write_metadata(updated_metadata)
        return self._build_stored_profile(normalized_profile_id, metadata=updated_metadata)

    def clear_runtime_configuration(self, profile_id: WorkerProfileId) -> StoredWorkerProfile:
        normalized_profile_id = self._normalize_profile_id(profile_id)
        self._load_identity(normalized_profile_id)
        metadata = self._load_metadata()
        runtime_configurations = dict(metadata.runtime_configurations)
        runtime_configurations.pop(normalized_profile_id, None)
        updated_metadata = _ProfileMetadata(
            default_profile_id=metadata.default_profile_id,
            runtime_configurations=runtime_configurations,
        )
        self._write_metadata(updated_metadata)
        return self._build_stored_profile(normalized_profile_id, metadata=updated_metadata)

    def build_runtime_launch_configuration(
        self,
        profile_id: WorkerProfileId | None = None,
        *,
        runtime_configuration: WorkerRuntimeConfiguration | None = None,
        extra_environment: dict[str, str] | None = None,
    ) -> RuntimeLaunchConfiguration:
        selected_profile = (
            self.get_default_profile()
            if profile_id is None
            else self._build_stored_profile(self._normalize_profile_id(profile_id))
        )
        resolved_runtime_configuration = (
            runtime_configuration or selected_profile.runtime_configuration
        )
        parent_environment = self._filter_parent_environment()
        injected_environment = self._build_runtime_environment_overrides(
            selected_profile=selected_profile,
            runtime_configuration=resolved_runtime_configuration,
            extra_environment=extra_environment or {},
        )
        full_environment = {**parent_environment, **injected_environment}
        redacted_environment = {
            key: ("<redacted>" if key == "WORKER_BEARER_TOKEN" else value)
            for key, value in sorted(full_environment.items())
        }
        return RuntimeLaunchConfiguration(
            selected_profile_id=selected_profile.profile_id,
            command=(sys.executable, "-m", "apps.worker_agent.main"),
            cwd=str(self._runtime_cwd),
            redacted_environment=redacted_environment,
            graceful_shutdown_timeout_seconds=_DEFAULT_GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS,
            restart_eligible=True,
            restart_reason="manual_profile_launch",
            _private_subprocess_environment=full_environment,
        )

    def delete_profile(self, profile_id: WorkerProfileId) -> ProfileResetResult:
        normalized_profile_id = self._normalize_profile_id(profile_id)
        self._load_identity(normalized_profile_id)
        metadata = self._load_metadata()
        runtime_configurations = dict(metadata.runtime_configurations)
        runtime_configurations.pop(normalized_profile_id, None)
        updated_metadata = _ProfileMetadata(
            default_profile_id=(
                None
                if metadata.default_profile_id == normalized_profile_id
                else metadata.default_profile_id
            ),
            runtime_configurations=runtime_configurations,
        )
        try:
            self._credential_store.delete_worker_identity(normalized_profile_id)
        except PairingAgentError as exc:
            raise self._map_store_error(exc) from exc
        self._write_metadata(updated_metadata)
        return ProfileResetResult(
            deleted_profile_id=normalized_profile_id,
            cleared_default_profile=metadata.default_profile_id == normalized_profile_id,
            core_worker_revoke_required=True,
            short_summary=(
                "Local worker profile deleted. Core worker registration remains unchanged "
                "until the operator revokes it."
            ),
        )

    def reset_local_worker_identity(
        self,
        *,
        profile_id: WorkerProfileId | None = None,
        confirm: bool,
    ) -> ProfileResetResult:
        if not confirm:
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.RESET_CONFIRMATION_REQUIRED,
                message="reset requires explicit confirmation",
            )
        selected_profile_id: WorkerProfileId = (
            WorkerProfileId(self._normalize_profile_id(profile_id))
            if profile_id is not None
            else WorkerProfileId(self._require_default_profile_id())
        )
        self._load_identity(selected_profile_id)
        return self.delete_profile(selected_profile_id)

    def detect_legacy_env_configuration(self) -> LegacyEnvConfigurationStatus:
        try:
            stat_result = self._legacy_env_path.lstat()
        except FileNotFoundError:
            return LegacyEnvConfigurationStatus(
                detected=False,
                file_type=LegacyConfigFileType.MISSING,
                migration_available=False,
            )
        if self._legacy_env_path.is_symlink():
            return LegacyEnvConfigurationStatus(
                detected=True,
                file_type=LegacyConfigFileType.SYMLINK,
                migration_available=False,
                security_warning=(
                    "Legacy worker environment file is symlinked. "
                    "Review it manually before any future migration."
                ),
            )
        if self._legacy_env_path.is_file():
            return LegacyEnvConfigurationStatus(
                detected=True,
                file_type=LegacyConfigFileType.FILE,
                migration_available=False,
                security_warning=(
                    "Legacy worker environment files may contain plaintext credentials "
                    "and are not imported automatically."
                ),
            )
        if self._legacy_env_path.is_dir():
            return LegacyEnvConfigurationStatus(
                detected=True,
                file_type=LegacyConfigFileType.DIRECTORY,
                migration_available=False,
                security_warning="Legacy worker environment path is not a regular file.",
            )
        del stat_result
        return LegacyEnvConfigurationStatus(
            detected=True,
            file_type=LegacyConfigFileType.OTHER,
            migration_available=False,
            security_warning="Legacy worker environment path is not a supported file type.",
        )

    def profile_store_health(self) -> ProfileStoreHealth:
        metadata = self._load_metadata()
        health = self._credential_store.health()
        return ProfileStoreHealth(
            credential_store_backend=self._credential_store.__class__.__name__,
            credential_store_status=health.status.value,
            default_profile_id=metadata.default_profile_id,
            metadata_store_present=self._metadata_path.exists(),
        )

    def _build_stored_profile(
        self,
        profile_id: str,
        *,
        metadata: _ProfileMetadata | None = None,
    ) -> StoredWorkerProfile:
        metadata = metadata or self._load_metadata()
        identity = self._load_identity(profile_id)
        return StoredWorkerProfile(
            profile_id=identity.profile_id,
            core_url=identity.core_url,
            worker_id=str(identity.worker_id),
            display_name=identity.display_name,
            agent_version=_agent_version_from_identity(identity),
            saved_at=identity.saved_at.astimezone(UTC).isoformat(),
            credential_store_backend=self._credential_store.__class__.__name__,
            legacy_configuration_detected=self.detect_legacy_env_configuration().detected,
            is_default=metadata.default_profile_id == identity.profile_id,
            runtime_configuration=metadata.runtime_configurations.get(identity.profile_id),
        )

    def _build_profile_summary(
        self,
        identity: StoredWorkerIdentity,
        *,
        is_default: bool,
        legacy_detected: bool,
    ) -> WorkerProfileSummary:
        return WorkerProfileSummary(
            profile_id=identity.profile_id,
            core_url=identity.core_url,
            worker_id=str(identity.worker_id),
            display_name=identity.display_name,
            agent_version=_agent_version_from_identity(identity),
            saved_at=identity.saved_at.astimezone(UTC).isoformat(),
            credential_store_backend=self._credential_store.__class__.__name__,
            legacy_configuration_detected=legacy_detected,
            is_default=is_default,
        )

    def _build_runtime_environment_overrides(
        self,
        *,
        selected_profile: StoredWorkerProfile,
        runtime_configuration: WorkerRuntimeConfiguration | None,
        extra_environment: dict[str, str],
    ) -> dict[str, str]:
        conflicting_keys = _PROTECTED_RUNTIME_ENVIRONMENT_KEYS.intersection(extra_environment)
        if conflicting_keys:
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.RUNTIME_ENV_CONFLICT,
                message="runtime environment attempted to replace protected worker variables",
            )
        environment = {
            "CORE_API_BASE_URL": _normalize_core_url(selected_profile.core_url),
            "WORKER_ID": _normalize_worker_id(selected_profile.worker_id),
            "WORKER_BEARER_TOKEN": self._load_identity(
                selected_profile.profile_id
            ).credential_value(),
        }
        if not environment["WORKER_BEARER_TOKEN"].strip():
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.CREDENTIAL_INVALID,
                message="stored worker credential is empty",
            )
        if runtime_configuration is not None:
            for field_name, env_name in _RUNTIME_CONFIGURATION_ENVIRONMENT_ALIASES.items():
                field_value = getattr(runtime_configuration, field_name)
                if field_value is None:
                    continue
                environment[env_name] = str(field_value)
        environment.update(extra_environment)
        return environment

    def _filter_parent_environment(self) -> dict[str, str]:
        filtered: dict[str, str] = {}
        for key in _DEFAULT_ALLOWED_ENVIRONMENT_KEYS:
            value = self._parent_environment.get(key)
            if value:
                filtered[key] = value
        for forbidden_key in _PROTECTED_RUNTIME_ENVIRONMENT_KEYS | {"ADMIN_API_TOKEN"}:
            filtered.pop(forbidden_key, None)
        return filtered

    def _list_profile_ids(self) -> list[str]:
        try:
            return sorted(self._credential_store.list_profiles())
        except PairingAgentError as exc:
            raise self._map_store_error(exc) from exc

    def _load_identity(self, profile_id: str) -> StoredWorkerIdentity:
        try:
            return self._credential_store.load_worker_identity(profile_id)
        except PairingAgentError as exc:
            raise self._map_store_error(exc, not_found_profile_id=profile_id) from exc

    def _require_default_profile_id(self) -> str:
        metadata = self._load_metadata()
        if metadata.default_profile_id is None:
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.DEFAULT_PROFILE_NOT_SET,
                message="default worker profile is not set",
            )
        return metadata.default_profile_id

    def _load_metadata(self) -> _ProfileMetadata:
        if not self._metadata_path.exists():
            return _ProfileMetadata(default_profile_id=None, runtime_configurations={})
        payload = json.loads(self._metadata_path.read_text(encoding="utf-8"))
        default_profile_id = payload.get("default_profile_id")
        raw_runtime_configurations = payload.get("runtime_configurations", {})
        runtime_configurations: dict[str, WorkerRuntimeConfiguration] = {}
        for profile_id, raw_configuration in raw_runtime_configurations.items():
            runtime_configurations[str(profile_id)] = WorkerRuntimeConfiguration.model_validate(
                raw_configuration
            )
        return _ProfileMetadata(
            default_profile_id=None if default_profile_id is None else str(default_profile_id),
            runtime_configurations=runtime_configurations,
        )

    def _write_metadata(self, metadata: _ProfileMetadata) -> None:
        self._metadata_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "default_profile_id": metadata.default_profile_id,
            "runtime_configurations": {
                profile_id: configuration.model_dump(mode="json", exclude_none=True)
                for profile_id, configuration in sorted(metadata.runtime_configurations.items())
            },
            "updated_at": self._now_provider().astimezone(UTC).isoformat(),
        }
        self._metadata_path.write_text(
            json.dumps(payload, sort_keys=True, indent=2),
            encoding="utf-8",
        )

    def _normalize_profile_id(self, profile_id: WorkerProfileId) -> str:
        value = str(profile_id).strip()
        if not value:
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.PROFILE_NOT_FOUND,
                message="worker profile was not found",
            )
        allowed_characters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
        if any(character not in allowed_characters for character in value):
            raise WorkerProfileError(
                code=WorkerProfileErrorCode.PROFILE_NOT_FOUND,
                message="worker profile was not found",
            )
        return value

    def _map_store_error(
        self,
        error: PairingAgentError,
        *,
        not_found_profile_id: str | None = None,
    ) -> WorkerProfileError:
        if error.code is PairingErrorCode.CREDENTIAL_MISSING:
            return WorkerProfileError(
                code=(
                    WorkerProfileErrorCode.PROFILE_NOT_FOUND
                    if not_found_profile_id is not None
                    else WorkerProfileErrorCode.CREDENTIAL_NOT_FOUND
                ),
                message=(
                    "worker profile was not found"
                    if not_found_profile_id is not None
                    else "stored worker credential was not found"
                ),
            )
        if error.code is PairingErrorCode.CREDENTIAL_STORE_UNAVAILABLE:
            return WorkerProfileError(
                code=WorkerProfileErrorCode.PROFILE_STORE_UNAVAILABLE,
                message="worker credential store is unavailable",
            )
        return WorkerProfileError(
            code=WorkerProfileErrorCode.CREDENTIAL_INVALID,
            message="stored worker credential is invalid",
        )


def _normalize_core_url(core_url: str) -> str:
    parsed = urlsplit(core_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise WorkerProfileError(
            code=WorkerProfileErrorCode.INVALID_CORE_URL,
            message="core URL must be an absolute http or https URL",
        )
    return core_url.rstrip("/")


def _normalize_worker_id(worker_id: str) -> str:
    try:
        return str(uuid.UUID(worker_id))
    except ValueError as exc:
        raise WorkerProfileError(
            code=WorkerProfileErrorCode.INVALID_WORKER_ID,
            message="worker ID must be a valid UUID",
        ) from exc


def _agent_version_from_identity(identity: StoredWorkerIdentity) -> str | None:
    value = identity.device_identity_metadata.get("agent_version")
    if value is None:
        return None
    return str(value)
