from __future__ import annotations

from pathlib import Path

from httpx import ASGITransport, AsyncClient

from personal_ai_os.api.app import create_app


async def test_liveness_endpoints_return_ok(tmp_path: Path, monkeypatch) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))
    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/health")
        live_response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"api": "ok"}}
    assert live_response.status_code == 200
    assert live_response.json() == {"status": "ok", "checks": {"api": "ok"}}


async def test_readiness_returns_ok_when_dependencies_are_ready(
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))
    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {"api": "ok", "database": "ok", "artifact_storage": "ok"},
    }


async def test_readiness_fails_safely_when_artifact_storage_is_missing(
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifact_root = tmp_path / "missing"
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))
    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "checks": {"api": "ok", "database": "ok", "artifact_storage": "error"},
    }
    assert str(artifact_root) not in response.text


async def test_readiness_exposes_no_database_url_when_database_is_unavailable(
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:change_me@127.0.0.1:59999/personal_ai_os",
    )
    monkeypatch.setenv(
        "ALEMBIC_DATABASE_URL",
        "postgresql+asyncpg://personal_ai_os:change_me@127.0.0.1:59999/personal_ai_os",
    )
    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "checks": {"api": "ok", "database": "error"}}
    assert "127.0.0.1:59999" not in response.text
    assert "change_me" not in response.text
