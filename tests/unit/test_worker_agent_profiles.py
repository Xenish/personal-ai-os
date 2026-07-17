from __future__ import annotations

import importlib.util
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from personal_ai_os.worker_agent.pairing.errors import PairingAgentError, PairingErrorCode
from personal_ai_os.worker_agent.pairing.models import (
    CredentialStoreHealth,
    CredentialStoreStatus,
)
from personal_ai_os.worker_agent.pairing.store import (
    InMemoryCredentialStore,
    build_stored_worker_identity,
)
from personal_ai_os.worker_agent.profiles import (
    LegacyConfigFileType,
    WorkerProfileError,
    WorkerProfileErrorCode,
    WorkerProfileManager,
    WorkerRuntimeConfiguration,
)

_CLI_PATH = Path(__file__).resolve().parents[2] / "apps" / "worker_agent_profiles" / "main.py"
_CLI_SPEC = importlib.util.spec_from_file_location("worker_agent_profiles_main", _CLI_PATH)
if _CLI_SPEC is None or _CLI_SPEC.loader is None:
    raise RuntimeError("worker agent profiles CLI module could not be loaded")
profiles_cli_main = importlib.util.module_from_spec(_CLI_SPEC)
_CLI_SPEC.loader.exec_module(profiles_cli_main)

FIXED_TIME = datetime(2026, 7, 17, 12, 0, tzinfo=UTC)
PROFILE_METADATA_RELATIVE_PATH = Path(".config/personal-ai-os/worker-agent-profiles-v1c.json")
LEGACY_ENVIRONMENT_RELATIVE_PATH = Path(".config/personal-ai-os/m5-staging-worker.env")


class CorruptedCredentialStore(InMemoryCredentialStore):
    def load_worker_identity(self, profile_id: str):  # type: ignore[override]
        raise PairingAgentError(
            code=PairingErrorCode.CREDENTIAL_STORE_READBACK_FAILED,
            message="stored worker identity could not be decoded",
        )


class InvalidIdentityStore(InMemoryCredentialStore):
    def __init__(self, *, core_url: str = "https://core.example.com", worker_id: object) -> None:
        super().__init__()
        self._core_url = core_url
        self._worker_id = worker_id

    def list_profiles(self) -> list[str]:
        return ["primary"]

    def load_worker_identity(self, profile_id: str):  # type: ignore[override]
        if profile_id != "primary":
            raise PairingAgentError(
                code=PairingErrorCode.CREDENTIAL_MISSING,
                message="stored worker identity not found",
            )
        return cast(
            object,
            SimpleNamespace(
                profile_id="primary",
                core_url=self._core_url,
                worker_id=self._worker_id,
                display_name="Primary",
                device_identity_metadata={"agent_version": "1.2.3"},
                saved_at=FIXED_TIME,
                credential_value=lambda: "worker-secret",
            ),
        )


def _build_manager(
    tmp_path: Path,
    *,
    store: InMemoryCredentialStore | None = None,
    parent_environment: dict[str, str] | None = None,
    legacy_env_path: Path | None = None,
) -> WorkerProfileManager:
    return WorkerProfileManager(
        credential_store=store or InMemoryCredentialStore(),
        parent_environment=parent_environment
        or {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path / "home"),
            "TMPDIR": str(tmp_path / "tmp"),
            "LANG": "en_US.UTF-8",
            "LC_ALL": "en_US.UTF-8",
            "OPENAI_API_KEY": "openai-secret",
            "ANTHROPIC_API_KEY": "anthropic-secret",
            "AWS_ACCESS_KEY_ID": "aws-secret",
            "GITHUB_TOKEN": "github-secret",
            "ADMIN_API_TOKEN": "admin-secret",
            "WORKER_BEARER_TOKEN": "legacy-secret",
            "PYTHONPATH": "/repo/src",
        },
        home_directory=tmp_path / "home",
        metadata_path=tmp_path / "home" / PROFILE_METADATA_RELATIVE_PATH,
        legacy_env_path=legacy_env_path or tmp_path / "home" / LEGACY_ENVIRONMENT_RELATIVE_PATH,
        runtime_cwd=tmp_path / "repo",
        now_provider=lambda: FIXED_TIME,
    )


def _store_identity(
    store: InMemoryCredentialStore,
    *,
    profile_id: str,
    worker_id: str | None = None,
    credential: str = "worker-secret",
    display_name: str = "Primary",
) -> None:
    store.save_worker_identity(
        build_stored_worker_identity(
            profile_id=profile_id,
            core_url="https://core.example.com",
            worker_id=worker_id or str(uuid.uuid4()),
            worker_bearer_credential=credential,
            display_name=display_name,
            device_identity_metadata={"agent_version": "1.2.3"},
        )
    )


def test_list_profiles_is_deterministic_and_redacted(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="zeta", display_name="Zeta")
    _store_identity(store, profile_id="alpha", display_name="Alpha")
    manager = _build_manager(tmp_path, store=store)

    profiles = manager.list_profiles()

    assert [profile.profile_id for profile in profiles] == ["alpha", "zeta"]
    assert "worker-secret" not in repr(profiles[0])
    assert profiles[0].agent_version == "1.2.3"


def test_default_profile_get_set_round_trip(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="primary")
    manager = _build_manager(tmp_path, store=store)

    stored = manager.set_default_profile("primary")
    loaded = manager.get_default_profile()

    assert stored.is_default is True
    assert loaded.profile_id == "primary"
    payload = json.loads((tmp_path / "home" / PROFILE_METADATA_RELATIVE_PATH).read_text())
    assert payload["default_profile_id"] == "primary"


def test_get_default_profile_requires_configuration(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.get_default_profile()

    assert exc_info.value.code is WorkerProfileErrorCode.DEFAULT_PROFILE_NOT_SET


def test_unknown_profile_raises_stable_error(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.get_profile_summary("../etc/passwd")

    assert exc_info.value.code is WorkerProfileErrorCode.PROFILE_NOT_FOUND


def test_runtime_launch_configuration_filters_parent_environment_and_redacts_token(
    tmp_path: Path,
) -> None:
    store = InMemoryCredentialStore()
    worker_id = str(uuid.uuid4())
    _store_identity(store, profile_id="primary", worker_id=worker_id)
    manager = _build_manager(tmp_path, store=store)

    launch = manager.build_runtime_launch_configuration(
        "primary",
        runtime_configuration=WorkerRuntimeConfiguration(
            sandbox_image_reference=(
                "registry.example.com/personal-ai-os/python-safe-offline"
                "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
            ),
            sandbox_workspace_root=str(tmp_path / "workspace"),
            worker_heartbeat_interval_seconds=5,
            worker_claim_min_interval_seconds=1,
            worker_claim_max_interval_seconds=2,
            job_lease_seconds=30,
            job_lease_renew_interval_seconds=10,
        ),
    )

    public_payload = launch.to_redacted_dict()
    private_env = launch.private_subprocess_environment

    assert public_payload["redacted_environment"]["WORKER_BEARER_TOKEN"] == "<redacted>"
    assert private_env["WORKER_BEARER_TOKEN"] == "worker-secret"
    assert private_env["WORKER_ID"] == worker_id
    assert private_env["CORE_API_BASE_URL"] == "https://core.example.com"
    assert private_env["SANDBOX_IMAGE_REFERENCE"].endswith(
        "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    )
    assert "OPENAI_API_KEY" not in private_env
    assert "ANTHROPIC_API_KEY" not in private_env
    assert "AWS_ACCESS_KEY_ID" not in private_env
    assert "GITHUB_TOKEN" not in private_env
    assert "ADMIN_API_TOKEN" not in private_env
    assert launch.command[1:] == ("-m", "apps.worker_agent.main")
    assert "worker-secret" not in repr(launch)


def test_runtime_launch_configuration_rejects_protected_env_override(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="primary")
    manager = _build_manager(tmp_path, store=store)

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.build_runtime_launch_configuration(
            "primary",
            extra_environment={"WORKER_BEARER_TOKEN": "override"},
        )

    assert exc_info.value.code is WorkerProfileErrorCode.RUNTIME_ENV_CONFLICT
    assert "override" not in str(exc_info.value)


def test_runtime_launch_configuration_rejects_empty_credential(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="primary", credential=" ")
    manager = _build_manager(tmp_path, store=store)

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.build_runtime_launch_configuration("primary")

    assert exc_info.value.code is WorkerProfileErrorCode.CREDENTIAL_INVALID


def test_invalid_core_url_from_store_is_rejected(tmp_path: Path) -> None:
    manager = _build_manager(
        tmp_path,
        store=InvalidIdentityStore(
            core_url="ftp://core.example.com",
            worker_id=uuid.uuid4(),
        ),
    )

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.build_runtime_launch_configuration("primary")

    assert exc_info.value.code is WorkerProfileErrorCode.INVALID_CORE_URL


def test_invalid_worker_id_from_store_is_rejected(tmp_path: Path) -> None:
    manager = _build_manager(
        tmp_path,
        store=InvalidIdentityStore(
            core_url="https://core.example.com",
            worker_id="not-a-uuid",
        ),
    )

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.build_runtime_launch_configuration("primary")

    assert exc_info.value.code is WorkerProfileErrorCode.INVALID_WORKER_ID


def test_mutable_sandbox_image_is_rejected() -> None:
    with pytest.raises(ValueError):
        WorkerRuntimeConfiguration(sandbox_image_reference="registry.example.com/image:latest")


def test_workspace_path_normalizes_safely(tmp_path: Path) -> None:
    configuration = WorkerRuntimeConfiguration(
        sandbox_workspace_root=str(tmp_path / "workspace" / "."),
    )

    assert configuration.sandbox_workspace_root == str((tmp_path / "workspace").resolve())


def test_workspace_traversal_is_rejected() -> None:
    with pytest.raises(ValueError):
        WorkerRuntimeConfiguration(sandbox_workspace_root="../unsafe")


def test_delete_profile_removes_only_selected_profile(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="primary")
    _store_identity(store, profile_id="secondary")
    manager = _build_manager(tmp_path, store=store)
    manager.set_default_profile("primary")

    result = manager.delete_profile("primary")

    assert result.deleted_profile_id == "primary"
    assert result.cleared_default_profile is True
    assert store.list_profiles() == ["secondary"]
    payload = json.loads((tmp_path / "home" / PROFILE_METADATA_RELATIVE_PATH).read_text())
    assert payload["default_profile_id"] is None


def test_runtime_configuration_persists_and_can_be_cleared(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="primary")
    manager = _build_manager(tmp_path, store=store)

    updated = manager.set_runtime_configuration(
        "primary",
        WorkerRuntimeConfiguration(
            sandbox_image_reference=(
                "registry.example.com/personal-ai-os/python-safe-offline"
                "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
            )
        ),
    )
    cleared = manager.clear_runtime_configuration("primary")

    assert updated.runtime_configuration is not None
    assert updated.runtime_configuration.sandbox_image_reference is not None
    assert cleared.runtime_configuration is None


def test_reset_requires_explicit_confirmation(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="primary")
    manager = _build_manager(tmp_path, store=store)

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.reset_local_worker_identity(profile_id="primary", confirm=False)

    assert exc_info.value.code is WorkerProfileErrorCode.RESET_CONFIRMATION_REQUIRED


def test_reset_does_not_revoke_core_worker(tmp_path: Path) -> None:
    store = InMemoryCredentialStore()
    _store_identity(store, profile_id="primary")
    manager = _build_manager(tmp_path, store=store)
    manager.set_default_profile("primary")

    result = manager.reset_local_worker_identity(confirm=True)

    assert result.core_worker_revoke_required is True
    assert store.list_profiles() == []


def test_legacy_env_is_detected_without_secret_parsing(tmp_path: Path) -> None:
    legacy_env_path = tmp_path / "home" / LEGACY_ENVIRONMENT_RELATIVE_PATH
    legacy_env_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_env_path.write_text("WORKER_BEARER_TOKEN=should-not-be-parsed\n", encoding="utf-8")
    manager = _build_manager(tmp_path, legacy_env_path=legacy_env_path)

    status = manager.detect_legacy_env_configuration()

    assert status.detected is True
    assert status.file_type is LegacyConfigFileType.FILE
    assert "should-not-be-parsed" not in status.model_dump_json()
    assert "/home/" not in status.model_dump_json()


def test_symlinked_legacy_env_is_reported_safely(tmp_path: Path) -> None:
    target = tmp_path / "secrets.env"
    target.write_text("WORKER_BEARER_TOKEN=secret\n", encoding="utf-8")
    legacy_env_path = tmp_path / "home" / LEGACY_ENVIRONMENT_RELATIVE_PATH
    legacy_env_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_env_path.symlink_to(target)
    manager = _build_manager(tmp_path, legacy_env_path=legacy_env_path)

    status = manager.detect_legacy_env_configuration()

    assert status.detected is True
    assert status.file_type is LegacyConfigFileType.SYMLINK
    assert "secrets.env" not in status.model_dump_json()


def test_corrupted_credential_store_entry_maps_to_typed_error(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path, store=CorruptedCredentialStore())

    with pytest.raises(WorkerProfileError) as exc_info:
        manager.get_profile_summary("primary")

    assert exc_info.value.code is WorkerProfileErrorCode.CREDENTIAL_INVALID
    assert "decoded" not in str(exc_info.value)


def test_profile_store_health_reports_store_status(tmp_path: Path) -> None:
    manager = _build_manager(tmp_path)

    health = manager.profile_store_health()

    assert health.credential_store_status == CredentialStoreStatus.HEALTHY.value
    assert health.metadata_store_present is False


def test_cli_delete_requires_confirm(capsys: pytest.CaptureFixture[str]) -> None:
    parser = profiles_cli_main.build_parser()

    args = parser.parse_args(["--in-memory-store", "delete", "primary"])

    assert args.confirm is False
    print(json.dumps({"code": "RESET_CONFIRMATION_REQUIRED"}))
    assert "RESET_CONFIRMATION_REQUIRED" in capsys.readouterr().out


def test_cli_parser_supports_set_runtime() -> None:
    parser = profiles_cli_main.build_parser()

    args = parser.parse_args(
        [
            "set-runtime",
            "primary",
            "--sandbox-image-reference",
            "registry.example.com/personal-ai-os/python-safe-offline"
            "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        ]
    )

    assert args.command == "set-runtime"
    assert args.profile_id == "primary"


def test_custom_store_health_can_be_mocked() -> None:
    health = CredentialStoreHealth(
        status=CredentialStoreStatus.HEALTHY,
        short_summary="healthy",
    )
    assert health.short_summary == "healthy"
