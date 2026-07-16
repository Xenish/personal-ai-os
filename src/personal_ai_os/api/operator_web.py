from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

_OPERATOR_WEB_DIST_DIR = Path("/app/operator_web/dist")
_MISSING_BUNDLE_DETAIL = "operator web bundle not found"
_MISSING_ASSET_DETAIL = "operator web asset not found"


def install_operator_web(app: FastAPI) -> None:
    dist_dir = _operator_web_dist_dir()

    @app.get("/operator", include_in_schema=False)
    @app.get("/operator/", include_in_schema=False)
    @app.get("/operator/{path:path}", include_in_schema=False)
    async def serve_operator_web(path: str = "") -> FileResponse:
        index_path = dist_dir / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail=_MISSING_BUNDLE_DETAIL)

        normalized_path = path.lstrip("/")
        candidate = dist_dir / normalized_path if normalized_path else index_path
        if normalized_path and candidate.is_file():
            return FileResponse(candidate)

        if normalized_path.startswith("assets/"):
            raise HTTPException(status_code=404, detail=_MISSING_ASSET_DETAIL)

        return FileResponse(index_path)


def _operator_web_dist_dir() -> Path:
    return _OPERATOR_WEB_DIST_DIR
