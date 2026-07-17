from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import SecretStr

from personal_ai_os.worker_agent.pairing.errors import PairingAgentError, PairingErrorCode
from personal_ai_os.worker_agent.pairing.models import (
    CredentialStoreHealth,
    CredentialStoreStatus,
    StoredWorkerIdentity,
)
from personal_ai_os.worker_agent.pairing.probes import CommandRunner
from personal_ai_os.worker_agent.pairing.redaction import redact_command_argv

KEYCHAIN_SERVICE_NAME = "com.personal-ai-os.worker-agent"
KEYCHAIN_INDEX_ACCOUNT = "__profile_index__"
KEYCHAIN_SCHEMA_VERSION = 1


class WorkerCredentialStore(Protocol):
    def save_worker_identity(self, identity: StoredWorkerIdentity) -> None: ...

    def load_worker_identity(self, profile_id: str) -> StoredWorkerIdentity: ...

    def has_worker_identity(self, profile_id: str) -> bool: ...

    def delete_worker_identity(self, profile_id: str) -> None: ...

    def list_profiles(self) -> list[str]: ...

    def replace_credential_atomically(self, identity: StoredWorkerIdentity) -> None: ...

    def health(self) -> CredentialStoreHealth: ...


class InMemoryCredentialStore:
    def __init__(self) -> None:
        self._items: dict[str, StoredWorkerIdentity] = {}

    def save_worker_identity(self, identity: StoredWorkerIdentity) -> None:
        self._items[identity.profile_id] = identity

    def load_worker_identity(self, profile_id: str) -> StoredWorkerIdentity:
        try:
            return self._items[profile_id]
        except KeyError as exc:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_MISSING,
                message="stored worker identity not found",
            ) from exc

    def has_worker_identity(self, profile_id: str) -> bool:
        return profile_id in self._items

    def delete_worker_identity(self, profile_id: str) -> None:
        self._items.pop(profile_id, None)

    def list_profiles(self) -> list[str]:
        return sorted(self._items)

    def replace_credential_atomically(self, identity: StoredWorkerIdentity) -> None:
        self._items[identity.profile_id] = identity

    def health(self) -> CredentialStoreHealth:
        return CredentialStoreHealth(
            status=CredentialStoreStatus.HEALTHY,
            short_summary="In-memory credential store is healthy.",
        )


class KeychainCredentialStore:
    def __init__(
        self,
        *,
        command_runner: CommandRunner,
        command_timeout_seconds: float = 2.0,
        maximum_output_bytes: int = 4096,
        home_directory: Path | None = None,
    ) -> None:
        self._command_runner = command_runner
        self._command_timeout_seconds = command_timeout_seconds
        self._maximum_output_bytes = maximum_output_bytes
        self._home_directory = home_directory or Path.home()

    def save_worker_identity(self, identity: StoredWorkerIdentity) -> None:
        payload = _serialize_identity(identity)
        existing = self.has_worker_identity(identity.profile_id)
        argv = (
            [
                "security",
                "add-generic-password",
                "-U" if existing else "-a",
            ]
            if existing
            else ["security", "add-generic-password"]
        )
        if existing:
            argv = [
                "security",
                "add-generic-password",
                "-U",
                "-s",
                KEYCHAIN_SERVICE_NAME,
                "-a",
                identity.profile_id,
                "-w",
                payload,
            ]
        else:
            argv = [
                "security",
                "add-generic-password",
                "-s",
                KEYCHAIN_SERVICE_NAME,
                "-a",
                identity.profile_id,
                "-w",
                payload,
            ]
        result = self._command_runner.run(
            argv,
            timeout_seconds=self._command_timeout_seconds,
            maximum_output_bytes=self._maximum_output_bytes,
        )
        if result.error_message == "command not found":
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_UNAVAILABLE,
                message="macOS Keychain CLI is unavailable",
            )
        if result.timed_out or result.exit_code != 0:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_WRITE_FAILED,
                message="failed to persist worker identity in macOS Keychain",
                remediation_code="credential_store_write_failed",
                remediation_hint="Retry pairing after Keychain access becomes available.",
            )
        self._save_profile_index(identity.profile_id)

    def load_worker_identity(self, profile_id: str) -> StoredWorkerIdentity:
        argv = [
            "security",
            "find-generic-password",
            "-w",
            "-s",
            KEYCHAIN_SERVICE_NAME,
            "-a",
            profile_id,
        ]
        result = self._command_runner.run(
            argv,
            timeout_seconds=self._command_timeout_seconds,
            maximum_output_bytes=self._maximum_output_bytes,
        )
        if result.error_message == "command not found":
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_UNAVAILABLE,
                message="macOS Keychain CLI is unavailable",
            )
        if result.exit_code != 0:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_MISSING,
                message="stored worker identity not found",
            )
        try:
            return _deserialize_identity(profile_id=profile_id, payload=result.stdout.strip())
        except (ValueError, json.JSONDecodeError) as exc:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_READBACK_FAILED,
                message="stored worker identity could not be decoded",
                remediation_code="credential_store_readback_failed",
                remediation_hint="Delete the affected worker profile and pair again.",
            ) from exc

    def has_worker_identity(self, profile_id: str) -> bool:
        try:
            self.load_worker_identity(profile_id)
        except PairingAgentError as exc:
            if exc.code is PairingErrorCode.CREDENTIAL_MISSING:
                return False
            raise
        return True

    def delete_worker_identity(self, profile_id: str) -> None:
        result = self._command_runner.run(
            [
                "security",
                "delete-generic-password",
                "-s",
                KEYCHAIN_SERVICE_NAME,
                "-a",
                profile_id,
            ],
            timeout_seconds=self._command_timeout_seconds,
            maximum_output_bytes=self._maximum_output_bytes,
        )
        if result.error_message == "command not found":
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_UNAVAILABLE,
                message="macOS Keychain CLI is unavailable",
            )
        if result.exit_code not in {0, 44}:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_WRITE_FAILED,
                message="failed to delete worker identity from macOS Keychain",
            )
        self._delete_profile_index_entry(profile_id)

    def list_profiles(self) -> list[str]:
        try:
            index_payload = self._load_index_payload()
        except PairingAgentError as exc:
            if exc.code is PairingErrorCode.CREDENTIAL_MISSING:
                return []
            raise
        if not index_payload:
            return []
        try:
            parsed = json.loads(index_payload)
        except json.JSONDecodeError as exc:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_READBACK_FAILED,
                message="stored profile index could not be decoded",
            ) from exc
        if not isinstance(parsed, list):
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_READBACK_FAILED,
                message="stored profile index is invalid",
            )
        return sorted(str(item) for item in parsed)

    def replace_credential_atomically(self, identity: StoredWorkerIdentity) -> None:
        self.save_worker_identity(identity)

    def health(self) -> CredentialStoreHealth:
        result = self._command_runner.run(
            ["security", "help"],
            timeout_seconds=self._command_timeout_seconds,
            maximum_output_bytes=self._maximum_output_bytes,
        )
        if result.error_message == "command not found":
            return CredentialStoreHealth(
                status=CredentialStoreStatus.UNAVAILABLE,
                short_summary="macOS Keychain CLI is unavailable.",
                remediation_code="credential_store_unavailable",
                remediation_hint="Run Worker Agent on a standard macOS environment.",
            )
        if result.timed_out or result.exit_code != 0:
            return CredentialStoreHealth(
                status=CredentialStoreStatus.UNAVAILABLE,
                short_summary="macOS Keychain is unavailable.",
                remediation_code="credential_store_unavailable",
                remediation_hint="Retry after Keychain access becomes available.",
            )
        return CredentialStoreHealth(
            status=CredentialStoreStatus.HEALTHY,
            short_summary="macOS Keychain is healthy.",
        )

    def debug_redacted_command(self, argv: list[str]) -> list[str]:
        return redact_command_argv(argv, home_directory=self._home_directory)

    def _save_profile_index(self, profile_id: str) -> None:
        profiles = set(self.list_profiles())
        profiles.add(profile_id)
        self._write_index_payload(json.dumps(sorted(profiles)))

    def _delete_profile_index_entry(self, profile_id: str) -> None:
        profiles = set(self.list_profiles())
        if profile_id not in profiles:
            return
        profiles.remove(profile_id)
        if profiles:
            self._write_index_payload(json.dumps(sorted(profiles)))
            return
        self._command_runner.run(
            [
                "security",
                "delete-generic-password",
                "-s",
                KEYCHAIN_SERVICE_NAME,
                "-a",
                KEYCHAIN_INDEX_ACCOUNT,
            ],
            timeout_seconds=self._command_timeout_seconds,
            maximum_output_bytes=self._maximum_output_bytes,
        )

    def _load_index_payload(self) -> str:
        result = self._command_runner.run(
            [
                "security",
                "find-generic-password",
                "-w",
                "-s",
                KEYCHAIN_SERVICE_NAME,
                "-a",
                KEYCHAIN_INDEX_ACCOUNT,
            ],
            timeout_seconds=self._command_timeout_seconds,
            maximum_output_bytes=self._maximum_output_bytes,
        )
        if result.exit_code != 0:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_MISSING,
                message="stored profile index not found",
            )
        return result.stdout.strip()

    def _write_index_payload(self, payload: str) -> None:
        result = self._command_runner.run(
            [
                "security",
                "add-generic-password",
                "-U",
                "-s",
                KEYCHAIN_SERVICE_NAME,
                "-a",
                KEYCHAIN_INDEX_ACCOUNT,
                "-w",
                payload,
            ],
            timeout_seconds=self._command_timeout_seconds,
            maximum_output_bytes=self._maximum_output_bytes,
        )
        if result.exit_code != 0:
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_STORE_WRITE_FAILED,
                message="failed to update stored profile index",
            )


def _serialize_identity(identity: StoredWorkerIdentity) -> str:
    return json.dumps(
        {
            "profile_id": identity.profile_id,
            "core_url": identity.core_url,
            "worker_id": str(identity.worker_id),
            "worker_bearer_credential": identity.worker_bearer_credential.get_secret_value(),
            "display_name": identity.display_name,
            "device_identity_metadata": identity.device_identity_metadata,
            "saved_at": identity.saved_at.isoformat(),
            "credential_schema_version": identity.credential_schema_version,
        },
        sort_keys=True,
    )


def _deserialize_identity(*, profile_id: str, payload: str) -> StoredWorkerIdentity:
    parsed = json.loads(payload)
    if not isinstance(parsed, dict):
        raise ValueError("invalid stored worker identity")
    return StoredWorkerIdentity(
        profile_id=profile_id,
        core_url=str(parsed["core_url"]),
        worker_id=uuid.UUID(str(parsed["worker_id"])),
        worker_bearer_credential=SecretStr(str(parsed["worker_bearer_credential"])),
        display_name=(
            None if parsed.get("display_name") is None else str(parsed.get("display_name"))
        ),
        device_identity_metadata=dict(parsed.get("device_identity_metadata", {})),
        saved_at=datetime.fromisoformat(str(parsed["saved_at"])),
        credential_schema_version=int(parsed["credential_schema_version"]),
    )


def build_stored_worker_identity(
    *,
    profile_id: str,
    core_url: str,
    worker_id: str,
    worker_bearer_credential: str,
    display_name: str | None,
    device_identity_metadata: dict[str, str],
) -> StoredWorkerIdentity:
    return StoredWorkerIdentity(
        profile_id=profile_id,
        core_url=core_url,
        worker_id=uuid.UUID(worker_id),
        worker_bearer_credential=SecretStr(worker_bearer_credential),
        display_name=display_name,
        device_identity_metadata=dict(device_identity_metadata),
        saved_at=datetime.now(UTC),
        credential_schema_version=KEYCHAIN_SCHEMA_VERSION,
    )
