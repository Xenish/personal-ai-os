from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from personal_ai_os.application.services.health import HealthService


@dataclass
class _FakeEngine:
    should_fail: bool = False


@dataclass
class _FakeDbFactory:
    engine: _FakeEngine


@dataclass
class _FakeArtifactStore:
    root_path: Path


async def test_liveness_reports_api_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = HealthService(
        db_factory=_FakeDbFactory(engine=_FakeEngine()),  # type: ignore[arg-type]
        artifact_store=_FakeArtifactStore(root_path=tmp_path),
    )

    health = service.get_liveness()

    assert health.status == "ok"
    assert health.checks == {"api": "ok"}


async def test_readiness_reports_ok_when_dependencies_are_ready(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_path.mkdir(exist_ok=True)

    async def fake_probe_database(engine: _FakeEngine) -> int:
        assert engine.should_fail is False
        return 1

    monkeypatch.setattr(
        "personal_ai_os.application.services.health.probe_database",
        fake_probe_database,
    )
    service = HealthService(
        db_factory=_FakeDbFactory(engine=_FakeEngine()),  # type: ignore[arg-type]
        artifact_store=_FakeArtifactStore(root_path=tmp_path),
    )

    health = await service.get_readiness()

    assert health.status == "ok"
    assert health.checks == {"api": "ok", "database": "ok", "artifact_storage": "ok"}


async def test_readiness_reports_database_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_path.mkdir(exist_ok=True)

    async def fake_probe_database(engine: _FakeEngine) -> int:
        raise OperationalError("SELECT 1", {}, Exception("db down"))

    monkeypatch.setattr(
        "personal_ai_os.application.services.health.probe_database",
        fake_probe_database,
    )
    service = HealthService(
        db_factory=_FakeDbFactory(engine=_FakeEngine(should_fail=True)),  # type: ignore[arg-type]
        artifact_store=_FakeArtifactStore(root_path=tmp_path),
    )

    health = await service.get_readiness()

    assert health.status == "error"
    assert health.checks == {"api": "ok", "database": "error"}


async def test_readiness_reports_artifact_storage_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_probe_database(engine: _FakeEngine) -> int:
        return 1

    monkeypatch.setattr(
        "personal_ai_os.application.services.health.probe_database",
        fake_probe_database,
    )
    service = HealthService(
        db_factory=_FakeDbFactory(engine=_FakeEngine()),  # type: ignore[arg-type]
        artifact_store=_FakeArtifactStore(root_path=tmp_path / "missing"),
    )

    health = await service.get_readiness()

    assert health.status == "error"
    assert health.checks == {"api": "ok", "database": "ok", "artifact_storage": "error"}
