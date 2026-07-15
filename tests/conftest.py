import os

import pytest

from personal_ai_os.settings import Settings


@pytest.fixture(autouse=True)
def configure_test_environment() -> None:
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("ADMIN_API_TOKEN", "test-admin-token")
    os.environ.setdefault("CORE_API_BASE_URL", "http://testserver")
    os.environ.setdefault("ALLOWED_HOSTS", "")
    os.environ.setdefault("CORS_ALLOWED_ORIGINS", "")
    os.environ.setdefault("TRUSTED_PROXY_COUNT", "0")
    os.environ.setdefault("LOG_LEVEL", "INFO")
    os.environ.setdefault("WORKER_ID", "00000000-0000-0000-0000-000000000000")
    os.environ.setdefault("WORKER_BEARER_TOKEN", "test-worker-token")
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:change_me@127.0.0.1:5433/personal_ai_os",
    )
    os.environ.setdefault(
        "ALEMBIC_DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:change_me@127.0.0.1:5433/personal_ai_os",
    )
    os.environ.setdefault("DB_POOL_SIZE", "5")
    os.environ.setdefault("DB_MAX_OVERFLOW", "10")
    os.environ.setdefault("DB_POOL_TIMEOUT_SECONDS", "30")
    os.environ.setdefault("JOB_LEASE_SECONDS", "60")
    os.environ.setdefault("JOB_LEASE_RENEW_INTERVAL_SECONDS", "20")
    os.environ.setdefault("JOB_RETRY_DELAY_SECONDS", "5")
    os.environ.setdefault("JOB_REAPER_INTERVAL_SECONDS", "10")
    os.environ.setdefault("MAINTENANCE_LOOP_INTERVAL_SECONDS", "10")
    os.environ.setdefault("MAINTENANCE_RECOVERY_BATCH_SIZE", "10")
    os.environ.setdefault("MAINTENANCE_STALE_RECONCILE_BATCH_SIZE", "25")
    os.environ.setdefault("MAINTENANCE_WORKER_LIVENESS_BATCH_SIZE", "25")
    os.environ.setdefault("MAINTENANCE_ADVISORY_LOCK_KEY", "41001")
    os.environ.setdefault("ARTIFACT_STORAGE_ROOT", ".data/test-artifacts")
    os.environ.setdefault("ARTIFACT_MAX_INPUT_SIZE_BYTES", str(5 * 1024 * 1024))
    os.environ.setdefault("ARTIFACT_MAX_OUTPUT_FILE_SIZE_BYTES", str(5 * 1024 * 1024))
    os.environ.setdefault("ARTIFACT_MAX_OUTPUT_ARTIFACT_COUNT", "10")
    os.environ.setdefault("ARTIFACT_MAX_OUTPUT_TOTAL_SIZE_BYTES", str(10 * 1024 * 1024))
    os.environ.setdefault(
        "SANDBOX_IMAGE_REFERENCE",
        (
            "registry.example.com/personal-ai-os/python-safe-offline"
            "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        ),
    )
    os.environ.setdefault("SANDBOX_TIMEOUT_SECONDS", "30")
    os.environ.setdefault("SANDBOX_MEMORY_MB", "256")
    os.environ.setdefault("SANDBOX_CPU_LIMIT", "1")
    os.environ.setdefault("SANDBOX_PID_LIMIT", "128")
    os.environ.setdefault("SANDBOX_TMPFS_SIZE_MB", "64")
    os.environ.setdefault("SANDBOX_STDOUT_PREVIEW_LIMIT_BYTES", str(16 * 1024))
    os.environ.setdefault("SANDBOX_STDERR_PREVIEW_LIMIT_BYTES", str(16 * 1024))
    os.environ.setdefault("SANDBOX_WORKSPACE_ROOT", ".data/test-sandbox-workspaces")
    os.environ.setdefault("SANDBOX_ALLOW_MUTABLE_IMAGE_TEST_OVERRIDE", "true")
    os.environ.setdefault("PYTHON_SCRIPT_MAX_ARGUMENT_COUNT", "32")
    os.environ.setdefault("PYTHON_SCRIPT_MAX_ARGUMENT_LENGTH", "1024")
    os.environ.setdefault("WORKER_HEARTBEAT_INTERVAL_SECONDS", "15")
    os.environ.setdefault("WORKER_DEGRADED_AFTER_SECONDS", "45")
    os.environ.setdefault("WORKER_OFFLINE_AFTER_SECONDS", "90")
    os.environ.setdefault("WORKER_CLAIM_MIN_INTERVAL_SECONDS", "3")
    os.environ.setdefault("WORKER_CLAIM_MAX_INTERVAL_SECONDS", "5")


@pytest.fixture
def settings() -> Settings:
    return Settings()
