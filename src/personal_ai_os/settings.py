from functools import cached_property

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: str = Field(default="local", alias="APP_ENV")
    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")
    admin_api_token: str = Field(default="dev-admin-token", alias="ADMIN_API_TOKEN")
    core_api_base_url: str = Field(default="http://localhost:8000", alias="CORE_API_BASE_URL")
    worker_id: str | None = Field(default=None, alias="WORKER_ID")
    worker_bearer_token: str | None = Field(default=None, alias="WORKER_BEARER_TOKEN")
    database_url: str = Field(
        default="postgresql+asyncpg://personal_ai_os:change_me@127.0.0.1:5433/personal_ai_os",
        alias="DATABASE_URL",
    )
    alembic_database_url: str | None = Field(default=None, alias="ALEMBIC_DATABASE_URL")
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

    @cached_property
    def effective_alembic_database_url(self) -> str:
        return self.alembic_database_url or self.database_url
