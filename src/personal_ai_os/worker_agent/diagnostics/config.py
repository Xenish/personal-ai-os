from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field, field_validator


class DiagnosticsConfig(BaseModel):
    core_url: str | None = None
    allow_insecure_local_core: bool = False
    minimum_python_version: str = "3.12"
    minimum_free_disk_bytes: int = Field(default=10 * 1024 * 1024 * 1024, ge=1)
    sandbox_image_reference: str | None = None
    required_optional_tools: list[str] = Field(default_factory=list)
    command_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    network_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    maximum_output_bytes: int = Field(default=4096, ge=256, le=65536)
    disk_usage_path: str = "/"

    @field_validator("required_optional_tools")
    @classmethod
    def normalize_required_optional_tools(cls, value: list[str]) -> list[str]:
        return sorted({item.strip().lower() for item in value if item.strip()})

    @field_validator("core_url")
    @classmethod
    def normalize_core_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("sandbox_image_reference")
    @classmethod
    def normalize_sandbox_image_reference(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("disk_usage_path")
    @classmethod
    def normalize_disk_usage_path(cls, value: str) -> str:
        return str(Path(value))
