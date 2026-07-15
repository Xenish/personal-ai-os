from __future__ import annotations

import tempfile
from dataclasses import dataclass

from personal_ai_os.artifacts.store import ArtifactStore
from personal_ai_os.persistence.db import DatabaseSessionFactory, probe_database


@dataclass(frozen=True)
class HealthStatus:
    status: str
    checks: dict[str, str]


class HealthService:
    def __init__(
        self,
        *,
        db_factory: DatabaseSessionFactory,
        artifact_store: ArtifactStore,
    ) -> None:
        self._db_factory = db_factory
        self._artifact_store = artifact_store

    def get_liveness(self) -> HealthStatus:
        return HealthStatus(status="ok", checks={"api": "ok"})

    async def get_readiness(self) -> HealthStatus:
        checks: dict[str, str] = {"api": "ok"}

        try:
            await probe_database(self._db_factory.engine)
        except Exception:
            checks["database"] = "error"
            return HealthStatus(status="error", checks=checks)
        checks["database"] = "ok"

        if (
            not self._artifact_store.root_path.exists()
            or not self._artifact_store.root_path.is_dir()
        ):
            checks["artifact_storage"] = "error"
            return HealthStatus(status="error", checks=checks)

        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=self._artifact_store.root_path,
                prefix="healthcheck-",
                delete=True,
            ) as handle:
                handle.write(b"ok")
                handle.flush()
        except OSError:
            checks["artifact_storage"] = "error"
            return HealthStatus(status="error", checks=checks)

        checks["artifact_storage"] = "ok"
        return HealthStatus(status="ok", checks=checks)
