from __future__ import annotations

import uuid

from httpx import ASGITransport, AsyncClient

from personal_ai_os.api.app import create_app
from personal_ai_os.settings import Settings


async def test_worker_self_status_returns_authenticated_worker(settings: Settings) -> None:
    app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        enroll = await client.post(
            "/api/v1/workers/enroll",
            json={
                "display_name": "m5-primary",
                "public_key": None,
                "capabilities": ["python", "docker"],
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
            },
        )
        worker_id = uuid.UUID(enroll.json()["worker_id"])
        approve = await client.post(
            f"/api/v1/workers/{worker_id}/approve",
            headers={"X-Admin-Token": settings.admin_api_token},
            json={
                "trust_level": "standard",
                "allowed_job_types": ["echo"],
                "max_concurrent_jobs": 1,
            },
        )
        credential = approve.json()["credential_token"]
        await client.post(
            f"/api/v1/workers/{worker_id}/heartbeat",
            headers={"Authorization": f"Bearer {credential}"},
            json={"payload": {"load": 0.1}},
        )

        response = await client.get(
            "/api/v1/workers/me",
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["worker_id"] == str(worker_id)
    assert payload["display_name"] == "m5-primary"
    assert payload["state"] == "online"
    assert payload["last_heartbeat_at"] is not None
