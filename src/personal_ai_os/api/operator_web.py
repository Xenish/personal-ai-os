from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


def install_operator_web(app: FastAPI) -> None:
    dist_dir = _operator_web_dist_dir()
    if not dist_dir.exists():
        return

    assets_dir = dist_dir / "assets"
    if assets_dir.exists():
        app.mount("/operator/assets", StaticFiles(directory=assets_dir), name="operator-assets")

    @app.get("/operator", include_in_schema=False)
    @app.get("/operator/{path:path}", include_in_schema=False)
    async def serve_operator_web(path: str = "") -> FileResponse:
        candidate = dist_dir / path
        if path and candidate.exists() and candidate.is_file():
            return FileResponse(candidate)

        index_path = dist_dir / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="operator web bundle not found")
        return FileResponse(index_path)


def _operator_web_dist_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "operator_web" / "dist"
