from __future__ import annotations

from pathlib import Path

from httpx import ASGITransport, AsyncClient

from personal_ai_os.api import operator_web
from personal_ai_os.api.app import create_app


async def test_operator_web_serves_root_nested_routes_and_static_assets(
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))

    dist_dir = tmp_path / "operator_web_dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>operator-web</body></html>")
    (assets_dir / "app.js").write_text("console.log('operator-web');")
    monkeypatch.setattr(operator_web, "_operator_web_dist_dir", lambda: dist_dir)

    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        root_response = await client.get("/operator")
        trailing_slash_response = await client.get("/operator/")
        nested_response = await client.get("/operator/jobs/job-1")
        asset_response = await client.get("/operator/assets/app.js")

    assert root_response.status_code == 200
    assert "operator-web" in root_response.text

    assert trailing_slash_response.status_code == 200
    assert "operator-web" in trailing_slash_response.text

    assert nested_response.status_code == 200
    assert "operator-web" in nested_response.text

    assert asset_response.status_code == 200
    assert asset_response.text == "console.log('operator-web');"


async def test_operator_web_missing_bundle_returns_explicit_not_found(
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(artifact_root))
    monkeypatch.setattr(
        operator_web,
        "_operator_web_dist_dir",
        lambda: tmp_path / "missing-operator-web-dist",
    )

    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        root_response = await client.get("/operator")
        nested_response = await client.get("/operator/jobs/job-1")
        asset_response = await client.get("/operator/assets/app.js")

    assert root_response.status_code == 404
    assert root_response.json() == {"detail": "operator web bundle not found"}
    assert str(tmp_path) not in root_response.text

    assert nested_response.status_code == 404
    assert nested_response.json() == {"detail": "operator web bundle not found"}

    assert asset_response.status_code == 404
    assert asset_response.json() == {"detail": "operator web bundle not found"}
