from __future__ import annotations

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from personal_ai_os.api.app import create_app
from personal_ai_os.settings import Settings


async def test_list_tools_requires_admin_token() -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/operator/tools")

    assert response.status_code == 401


async def test_list_tools_returns_seeded_native_tools(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/tools",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["next_cursor"] is None
    tool_ids = [
        item["tool_id"] for item in sorted(payload["items"], key=lambda item: item["tool_id"])
    ]
    assert tool_ids == [
        "echo",
        "python_script",
    ]
    python_tool = next(item for item in payload["items"] if item["tool_id"] == "python_script")
    assert python_tool["binding"]["job_type"] == "python_script"
    assert python_tool["binding"]["execution_profile"] == "python-safe-offline-v1"
    assert python_tool["required_worker_capabilities"] == ["docker", "python_script_v1"]
    serialized = str(payload)
    assert "handler" not in serialized.lower()
    assert "class_path" not in serialized.lower()


async def test_tool_detail_returns_safe_manifest_data(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/tools/echo",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["tool_id"] == "echo"
    assert payload["active_version"] == "1.0.0"
    assert payload["binding"]["binding_type"] == "echo_job"
    assert payload["immutable_manifest_hash"]
    assert "storage_key" not in str(payload)
    assert "credential_hash" not in str(payload)


async def test_tool_versions_returns_history(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/operator/tools/python_script/versions",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["items"]) == 1
    item = payload["items"][0]
    assert item["tool_id"] == "python_script"
    assert item["is_active"] is True
    assert item["binding"]["binding_type"] == "python_script_draft_artifact_enqueue"


async def test_tool_endpoints_return_404_for_unknown_tool(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        detail = await client.get(
            "/api/v1/operator/tools/missing",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        versions = await client.get(
            "/api/v1/operator/tools/missing/versions",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert detail.status_code == 404
    assert versions.status_code == 404


async def test_tool_list_pagination_is_stable(settings: Settings) -> None:
    app = create_app()

    async with _client(app) as client:
        first = await client.get(
            "/api/v1/operator/tools?limit=1",
            headers={"X-Admin-Token": settings.admin_api_token},
        )
        second = await client.get(
            f"/api/v1/operator/tools?limit=1&cursor={first.json()['next_cursor']}",
            headers={"X-Admin-Token": settings.admin_api_token},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(first.json()["items"]) == 1
    assert len(second.json()["items"]) == 1
    assert first.json()["items"][0]["tool_id"] != second.json()["items"][0]["tool_id"]


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
