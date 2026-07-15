from __future__ import annotations

import ipaddress
from functools import cached_property
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["development", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_PLACEHOLDER_PASSWORD_MARKERS = {
    "change_me",
    "example",
    "password",
    "replace-me",
    "replace_me",
    "secret",
    "token",
}
_PLACEHOLDER_TOKEN_MARKERS = {
    "dev-admin-token",
    "replace-me",
    "replace_me",
    "changeme",
    "change_me",
    "example",
    "test-admin-token",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        enable_decoding=False,
    )

    app_env: AppEnv = Field(default="development", alias="APP_ENV")
    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")
    admin_api_token: str = Field(default="dev-admin-token", alias="ADMIN_API_TOKEN")
    core_api_base_url: str = Field(default="http://localhost:8000", alias="CORE_API_BASE_URL")
    allowed_hosts: list[str] = Field(default_factory=list, alias="ALLOWED_HOSTS")
    cors_allowed_origins: list[str] = Field(default_factory=list, alias="CORS_ALLOWED_ORIGINS")
    trusted_proxy_count: int = Field(default=0, alias="TRUSTED_PROXY_COUNT", ge=0)
    log_level: LogLevel = Field(default="INFO", alias="LOG_LEVEL")
    worker_id: str | None = Field(default=None, alias="WORKER_ID")
    worker_bearer_token: str | None = Field(default=None, alias="WORKER_BEARER_TOKEN")
    database_url: str = Field(
        default="postgresql+asyncpg://personal_ai_os:change_me@127.0.0.1:5433/personal_ai_os",
        alias="DATABASE_URL",
    )
    alembic_database_url: str | None = Field(default=None, alias="ALEMBIC_DATABASE_URL")
    db_pool_size: int = Field(default=5, alias="DB_POOL_SIZE", ge=1, le=50)
    db_max_overflow: int = Field(default=10, alias="DB_MAX_OVERFLOW", ge=0, le=50)
    db_pool_timeout_seconds: float = Field(
        default=30.0,
        alias="DB_POOL_TIMEOUT_SECONDS",
        gt=0,
        le=120,
    )
    job_lease_seconds: int = Field(default=60, alias="JOB_LEASE_SECONDS")
    job_lease_renew_interval_seconds: int = Field(
        default=20,
        alias="JOB_LEASE_RENEW_INTERVAL_SECONDS",
    )
    job_retry_delay_seconds: int = Field(default=5, alias="JOB_RETRY_DELAY_SECONDS")
    job_reaper_interval_seconds: int = Field(default=10, alias="JOB_REAPER_INTERVAL_SECONDS")
    maintenance_loop_interval_seconds: int = Field(
        default=10,
        alias="MAINTENANCE_LOOP_INTERVAL_SECONDS",
    )
    maintenance_recovery_batch_size: int = Field(
        default=10,
        alias="MAINTENANCE_RECOVERY_BATCH_SIZE",
    )
    maintenance_stale_reconcile_batch_size: int = Field(
        default=25,
        alias="MAINTENANCE_STALE_RECONCILE_BATCH_SIZE",
    )
    maintenance_worker_liveness_batch_size: int = Field(
        default=25,
        alias="MAINTENANCE_WORKER_LIVENESS_BATCH_SIZE",
    )
    maintenance_advisory_lock_key: int = Field(
        default=41001,
        alias="MAINTENANCE_ADVISORY_LOCK_KEY",
    )
    artifact_storage_root: str = Field(
        default=".data/artifacts",
        alias="ARTIFACT_STORAGE_ROOT",
    )
    artifact_max_input_size_bytes: int = Field(
        default=5 * 1024 * 1024,
        alias="ARTIFACT_MAX_INPUT_SIZE_BYTES",
    )
    artifact_max_output_file_size_bytes: int = Field(
        default=5 * 1024 * 1024,
        alias="ARTIFACT_MAX_OUTPUT_FILE_SIZE_BYTES",
    )
    artifact_max_output_artifact_count: int = Field(
        default=10,
        alias="ARTIFACT_MAX_OUTPUT_ARTIFACT_COUNT",
    )
    artifact_max_output_total_size_bytes: int = Field(
        default=10 * 1024 * 1024,
        alias="ARTIFACT_MAX_OUTPUT_TOTAL_SIZE_BYTES",
    )
    sandbox_image_reference: str = Field(
        default=(
            "registry.example.com/personal-ai-os/python-safe-offline"
            "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        ),
        alias="SANDBOX_IMAGE_REFERENCE",
    )
    sandbox_timeout_seconds: int = Field(default=30, alias="SANDBOX_TIMEOUT_SECONDS", gt=0)
    sandbox_memory_mb: int = Field(default=256, alias="SANDBOX_MEMORY_MB", gt=0)
    sandbox_cpu_limit: float = Field(default=1.0, alias="SANDBOX_CPU_LIMIT", gt=0)
    sandbox_pid_limit: int = Field(default=128, alias="SANDBOX_PID_LIMIT", gt=0)
    sandbox_tmpfs_size_mb: int = Field(default=64, alias="SANDBOX_TMPFS_SIZE_MB", gt=0)
    sandbox_stdout_preview_limit_bytes: int = Field(
        default=16 * 1024,
        alias="SANDBOX_STDOUT_PREVIEW_LIMIT_BYTES",
        ge=0,
    )
    sandbox_stderr_preview_limit_bytes: int = Field(
        default=16 * 1024,
        alias="SANDBOX_STDERR_PREVIEW_LIMIT_BYTES",
        ge=0,
    )
    sandbox_workspace_root: str = Field(
        default=".data/sandbox-workspaces",
        alias="SANDBOX_WORKSPACE_ROOT",
    )
    sandbox_allow_mutable_image_test_override: bool = Field(
        default=False,
        alias="SANDBOX_ALLOW_MUTABLE_IMAGE_TEST_OVERRIDE",
    )
    python_script_max_argument_count: int = Field(
        default=32,
        alias="PYTHON_SCRIPT_MAX_ARGUMENT_COUNT",
        ge=0,
    )
    python_script_max_argument_length: int = Field(
        default=1024,
        alias="PYTHON_SCRIPT_MAX_ARGUMENT_LENGTH",
        ge=1,
    )
    worker_degraded_after_seconds: int = Field(
        default=45,
        alias="WORKER_DEGRADED_AFTER_SECONDS",
    )
    worker_offline_after_seconds: int = Field(
        default=90,
        alias="WORKER_OFFLINE_AFTER_SECONDS",
    )
    worker_poll_interval_seconds: int = Field(default=5, alias="WORKER_POLL_INTERVAL_SECONDS")
    worker_heartbeat_interval_seconds: int = Field(
        default=15,
        alias="WORKER_HEARTBEAT_INTERVAL_SECONDS",
    )
    worker_claim_min_interval_seconds: float = Field(
        default=3,
        alias="WORKER_CLAIM_MIN_INTERVAL_SECONDS",
    )
    worker_claim_max_interval_seconds: float = Field(
        default=5,
        alias="WORKER_CLAIM_MAX_INTERVAL_SECONDS",
    )
    operator_max_page_size: int = Field(default=100, alias="OPERATOR_MAX_PAGE_SIZE", ge=1)
    worker_pairing_code_ttl_seconds: int = Field(
        default=900,
        alias="WORKER_PAIRING_CODE_TTL_SECONDS",
        ge=1,
    )
    worker_pairing_bootstrap_ttl_seconds: int = Field(
        default=1800,
        alias="WORKER_PAIRING_BOOTSTRAP_TTL_SECONDS",
        ge=1,
    )

    @field_validator("app_env", mode="before")
    @classmethod
    def normalize_app_env(cls, value: object) -> object:
        if isinstance(value, str) and value.lower() == "local":
            return "development"
        return value

    @field_validator("allowed_hosts", "cors_allowed_origins", mode="before")
    @classmethod
    def parse_list_env(cls, value: object) -> object:
        if value is None:
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            return [item.strip() for item in stripped.split(",") if item.strip()]
        return value

    @field_validator("api_host")
    @classmethod
    def validate_api_host(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("API_HOST must not be empty")
        return value

    @field_validator("core_api_base_url")
    @classmethod
    def validate_core_api_base_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("CORE_API_BASE_URL must be an absolute http or https URL")
        return value.rstrip("/")

    @field_validator("admin_api_token", mode="before")
    @classmethod
    def normalize_admin_token(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("artifact_storage_root")
    @classmethod
    def normalize_artifact_storage_root(cls, value: str) -> str:
        return str(Path(value).expanduser())

    @field_validator("sandbox_workspace_root")
    @classmethod
    def normalize_workspace_root(cls, value: str) -> str:
        return str(Path(value).expanduser())

    @model_validator(mode="after")
    def validate_environment(self) -> Settings:
        if self.app_env != "test":
            if self.worker_claim_min_interval_seconds > self.worker_claim_max_interval_seconds:
                raise ValueError(
                    "WORKER_CLAIM_MIN_INTERVAL_SECONDS must be less than or equal to "
                    "WORKER_CLAIM_MAX_INTERVAL_SECONDS"
                )
            if self.job_lease_renew_interval_seconds >= self.job_lease_seconds:
                raise ValueError(
                    "JOB_LEASE_RENEW_INTERVAL_SECONDS must be less than JOB_LEASE_SECONDS"
                )
            if self.worker_degraded_after_seconds >= self.worker_offline_after_seconds:
                raise ValueError(
                    "WORKER_DEGRADED_AFTER_SECONDS must be less than WORKER_OFFLINE_AFTER_SECONDS"
                )
        if self.db_max_overflow < 0:
            raise ValueError("DB_MAX_OVERFLOW must be non-negative")
        if self.app_env in {"staging", "production"}:
            self._validate_non_development_runtime()
        return self

    @cached_property
    def effective_alembic_database_url(self) -> str:
        return self.alembic_database_url or self.database_url

    @cached_property
    def artifact_storage_root_path(self) -> Path:
        return Path(self.artifact_storage_root).expanduser()

    @cached_property
    def sandbox_workspace_root_path(self) -> Path:
        return Path(self.sandbox_workspace_root).expanduser()

    @cached_property
    def admin_api_token_value(self) -> str:
        return self.admin_api_token

    def _validate_non_development_runtime(self) -> None:
        admin_token = self.admin_api_token_value
        if not admin_token or _looks_like_placeholder_token(admin_token):
            raise ValueError(
                "ADMIN_API_TOKEN must be a non-placeholder secret in staging/production"
            )

        if not self.allowed_hosts or any(host == "*" for host in self.allowed_hosts):
            raise ValueError("ALLOWED_HOSTS must be explicitly configured in staging/production")

        if any(origin == "*" for origin in self.cors_allowed_origins):
            raise ValueError(
                "CORS_ALLOWED_ORIGINS must not include wildcard origins in staging/production"
            )

        base_url = urlsplit(self.core_api_base_url)
        if base_url.scheme != "https":
            raise ValueError("CORE_API_BASE_URL must use https in staging/production")

        self._validate_database_url(self.database_url, field_name="DATABASE_URL")
        if self.alembic_database_url is not None:
            self._validate_database_url(
                self.alembic_database_url,
                field_name="ALEMBIC_DATABASE_URL",
            )

        if not self.artifact_storage_root_path.is_absolute():
            raise ValueError("ARTIFACT_STORAGE_ROOT must be an absolute path in staging/production")

        if not self.sandbox_workspace_root_path.is_absolute():
            raise ValueError(
                "SANDBOX_WORKSPACE_ROOT must be an absolute path in staging/production"
            )

    def _validate_database_url(self, database_url: str, *, field_name: str) -> None:
        parsed = urlsplit(database_url)
        if parsed.scheme.startswith("sqlite"):
            raise ValueError(f"{field_name} must not use SQLite in staging/production")
        hostname = parsed.hostname
        if hostname is None:
            raise ValueError(f"{field_name} must include a database hostname")
        if _is_local_hostname(hostname):
            raise ValueError(f"{field_name} must not point to localhost in staging/production")
        if any(marker in database_url.lower() for marker in _PLACEHOLDER_PASSWORD_MARKERS):
            raise ValueError(f"{field_name} contains an obvious placeholder credential")


def _is_local_hostname(hostname: str) -> bool:
    if hostname in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return hostname.endswith(".local")
    return address.is_loopback


def _looks_like_placeholder_token(token: str) -> bool:
    normalized = token.strip().lower()
    if normalized in _PLACEHOLDER_TOKEN_MARKERS:
        return True
    return any(marker in normalized for marker in {"example", "change-me", "replace-me"})
