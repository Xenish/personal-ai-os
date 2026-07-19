from __future__ import annotations

import pytest_asyncio

from personal_ai_os.settings import Settings
from tests.integration.state_isolation import (
    clear_worker_job_state,
    ensure_native_echo_tool_state,
)


@pytest_asyncio.fixture
async def native_echo_tool_state(settings: Settings) -> None:
    await ensure_native_echo_tool_state(settings)


@pytest_asyncio.fixture
async def isolated_worker_job_state(
    native_echo_tool_state: None,
    settings: Settings,
) -> None:
    await clear_worker_job_state(settings)
