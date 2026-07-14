import os

import pytest

from personal_ai_os.settings import Settings


@pytest.fixture(autouse=True)
def configure_test_environment() -> None:
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("ADMIN_API_TOKEN", "test-admin-token")
    os.environ.setdefault("CORE_API_BASE_URL", "http://testserver")
    os.environ.setdefault("WORKER_ID", "00000000-0000-0000-0000-000000000000")
    os.environ.setdefault("WORKER_BEARER_TOKEN", "test-worker-token")
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:change_me@localhost:5432/personal_ai_os",
    )
    os.environ.setdefault(
        "ALEMBIC_DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:change_me@localhost:5432/personal_ai_os",
    )
    os.environ.setdefault("JOB_LEASE_SECONDS", "60")
    os.environ.setdefault("WORKER_HEARTBEAT_INTERVAL_SECONDS", "15")
    os.environ.setdefault("WORKER_CLAIM_POLL_INTERVAL_SECONDS", "3")
    os.environ.setdefault("WORKER_LEASE_RENEWAL_INTERVAL_SECONDS", "20")


@pytest.fixture
def settings() -> Settings:
    return Settings()
