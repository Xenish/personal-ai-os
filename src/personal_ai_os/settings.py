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
        default="postgresql+asyncpg://personal_ai_os:change_me@localhost:5432/personal_ai_os",
        alias="DATABASE_URL",
    )
    alembic_database_url: str | None = Field(default=None, alias="ALEMBIC_DATABASE_URL")
    job_lease_seconds: int = Field(default=60, alias="JOB_LEASE_SECONDS")
    worker_poll_interval_seconds: int = Field(default=5, alias="WORKER_POLL_INTERVAL_SECONDS")
    worker_heartbeat_interval_seconds: int = Field(
        default=15,
        alias="WORKER_HEARTBEAT_INTERVAL_SECONDS",
    )
    worker_claim_poll_interval_seconds: int = Field(
        default=3,
        alias="WORKER_CLAIM_POLL_INTERVAL_SECONDS",
    )
    worker_lease_renewal_interval_seconds: int = Field(
        default=20,
        alias="WORKER_LEASE_RENEWAL_INTERVAL_SECONDS",
    )

    @cached_property
    def effective_alembic_database_url(self) -> str:
        return self.alembic_database_url or self.database_url
