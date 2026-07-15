from __future__ import annotations

import pytest
from pydantic import ValidationError

from personal_ai_os.settings import Settings


def test_local_app_env_is_normalized_to_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")

    settings = Settings()

    assert settings.app_env == "development"


def test_staging_rejects_placeholder_admin_token(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_staging_env(monkeypatch)
    monkeypatch.setenv("ADMIN_API_TOKEN", "dev-admin-token")

    with pytest.raises(ValidationError):
        Settings()


def test_staging_rejects_localhost_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_staging_env(monkeypatch)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:strong-password@localhost:5432/personal_ai_os",
    )

    with pytest.raises(ValidationError):
        Settings()


def test_staging_rejects_relative_artifact_root(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_staging_env(monkeypatch)
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", ".data/artifacts")

    with pytest.raises(ValidationError):
        Settings()


def test_staging_rejects_wildcard_cors(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_staging_env(monkeypatch)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "*")

    with pytest.raises(ValidationError):
        Settings()


def test_staging_rejects_missing_allowed_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_staging_env(monkeypatch)
    monkeypatch.setenv("ALLOWED_HOSTS", "")

    with pytest.raises(ValidationError):
        Settings()


def test_staging_requires_https_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_staging_env(monkeypatch)
    monkeypatch.setenv("CORE_API_BASE_URL", "http://core.example.com")

    with pytest.raises(ValidationError):
        Settings()


def test_staging_accepts_explicit_cloud_safe_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_staging_env(monkeypatch)

    settings = Settings()

    assert settings.app_env == "staging"
    assert settings.allowed_hosts == ["core.example.com"]
    assert settings.cors_allowed_origins == ["https://operator.example.com"]


def test_staging_control_plane_does_not_reject_placeholder_sandbox_image_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_staging_env(monkeypatch)
    monkeypatch.setenv(
        "SANDBOX_IMAGE_REFERENCE",
        "registry.example.com/personal-ai-os/python-safe-offline@sha256:replace-with-real-digest",
    )

    settings = Settings()

    assert (
        settings.sandbox_image_reference
        == "registry.example.com/personal-ai-os/python-safe-offline@sha256:replace-with-real-digest"
    )


def test_trusted_proxy_count_must_be_non_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "-1")

    with pytest.raises(ValidationError):
        Settings()


def _configure_staging_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("ADMIN_API_TOKEN", "super-secret-admin-token")
    monkeypatch.setenv("CORE_API_BASE_URL", "https://core.example.com")
    monkeypatch.setenv("ALLOWED_HOSTS", "core.example.com")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://operator.example.com")
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "1")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:secure-passphrase@db.internal.company:5432/personal_ai_os",
    )
    monkeypatch.setenv(
        "ALEMBIC_DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:secure-passphrase@db.internal.company:5432/personal_ai_os",
    )
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", "/var/lib/personal-ai-os/artifacts")
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", "/var/lib/personal-ai-os/sandbox-workspaces")
