from __future__ import annotations

from pathlib import Path

from httpx import ASGITransport, AsyncClient

from personal_ai_os.api.app import create_app


async def test_cors_defaults_to_deny(tmp_path: Path, monkeypatch) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "")
    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/health", headers={"Origin": "https://operator.example.com"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


async def test_trusted_host_middleware_rejects_unlisted_host(
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://evil.example.com"
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 400
