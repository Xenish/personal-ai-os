from __future__ import annotations

import asyncio
import importlib.util
import json
import uuid
from pathlib import Path

import httpx
import pytest

from personal_ai_os.worker_agent.pairing.client import PairingApiClient
from personal_ai_os.worker_agent.pairing.errors import PairingAgentError, PairingErrorCode
from personal_ai_os.worker_agent.pairing.models import (
    CredentialStoreStatus,
    PairingClaimRequest,
    PairingSessionResult,
    PairingSessionState,
)
from personal_ai_os.worker_agent.pairing.probes import CommandExecutionResult
from personal_ai_os.worker_agent.pairing.redaction import redact_command_argv
from personal_ai_os.worker_agent.pairing.session import PairingSessionService
from personal_ai_os.worker_agent.pairing.store import (
    InMemoryCredentialStore,
    KeychainCredentialStore,
    build_stored_worker_identity,
)

_CLI_PATH = Path(__file__).resolve().parents[2] / "apps" / "worker_agent_pairing" / "main.py"
_CLI_SPEC = importlib.util.spec_from_file_location("worker_agent_pairing_main", _CLI_PATH)
if _CLI_SPEC is None or _CLI_SPEC.loader is None:
    raise RuntimeError("worker agent pairing CLI module could not be loaded")
pairing_cli_main = importlib.util.module_from_spec(_CLI_SPEC)
_CLI_SPEC.loader.exec_module(pairing_cli_main)


class FakeCommandRunner:
    def __init__(self, results: dict[tuple[str, ...], CommandExecutionResult]) -> None:
        self._results = results

    def run(
        self,
        argv: list[str],
        *,
        timeout_seconds: float,
        maximum_output_bytes: int,
    ) -> CommandExecutionResult:
        del timeout_seconds, maximum_output_bytes
        return self._results.get(
            tuple(argv),
            CommandExecutionResult(
                argv=tuple(argv),
                exit_code=None,
                stdout="",
                stderr="",
                timed_out=False,
                truncated=False,
                error_message="command not found",
            ),
        )


def test_in_memory_store_round_trip() -> None:
    store = InMemoryCredentialStore()
    identity = build_stored_worker_identity(
        profile_id="primary",
        core_url="https://core.example.com",
        worker_id=str(uuid.uuid4()),
        worker_bearer_credential="worker-secret",
        display_name="M5 Primary",
        device_identity_metadata={"device": "m5"},
    )

    store.save_worker_identity(identity)

    loaded = store.load_worker_identity("primary")
    assert loaded.core_url == "https://core.example.com"
    assert loaded.credential_value() == "worker-secret"
    assert store.list_profiles() == ["primary"]


def test_keychain_store_redacts_secret_command_args() -> None:
    store = KeychainCredentialStore(
        command_runner=FakeCommandRunner({}),
        home_directory=Path("/Users/tester"),
    )

    redacted = store.debug_redacted_command(
        ["security", "add-generic-password", "-w", "worker-secret", "-a", "primary"]
    )

    assert "worker-secret" not in redacted
    assert redacted[3] == "<redacted>"


def test_keychain_store_health_unavailable_when_security_missing() -> None:
    store = KeychainCredentialStore(command_runner=FakeCommandRunner({}))

    health = store.health()

    assert health.status is CredentialStoreStatus.UNAVAILABLE


@pytest.mark.asyncio
async def test_pairing_client_rejects_invalid_core_url() -> None:
    with pytest.raises(PairingAgentError) as exc_info:
        PairingApiClient(core_url="ftp://core.example.com")

    assert exc_info.value.code is PairingErrorCode.INVALID_CORE_URL


@pytest.mark.asyncio
async def test_pairing_client_rejects_insecure_core_url() -> None:
    with pytest.raises(PairingAgentError) as exc_info:
        PairingApiClient(core_url="http://core.example.com")

    assert exc_info.value.code is PairingErrorCode.INSECURE_CORE_URL


@pytest.mark.asyncio
async def test_pairing_client_claim_maps_invalid_code() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/worker-pairings/claim"
        return httpx.Response(403, json={"detail": "invalid pairing code"})

    client = PairingApiClient(
        core_url="https://core.example.com",
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://core.example.com",
        ),
    )
    with pytest.raises(PairingAgentError) as exc_info:
        await client.claim_pairing(
            PairingClaimRequest(
                core_url="https://core.example.com",
                pairing_code="PAIR-1234",
                display_name="M5 Primary",
            )
        )
    await client.close()

    assert exc_info.value.code is PairingErrorCode.PAIRING_CODE_INVALID
    assert "PAIR-1234" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_pairing_client_status_uses_bootstrap_bearer_auth() -> None:
    pairing_id = uuid.uuid4()

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer bootstrap-secret"
        return httpx.Response(
            200,
            json={
                "pairing_id": str(pairing_id),
                "status": "pending",
                "worker_id": None,
                "worker_credential": None,
            },
        )

    client = PairingApiClient(
        core_url="https://core.example.com",
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://core.example.com",
        ),
    )

    result = await client.get_pairing_status(
        pairing_id=pairing_id,
        bootstrap_secret="bootstrap-secret",
    )
    await client.close()

    assert result.status == "pending"


@pytest.mark.asyncio
async def test_pairing_client_wait_times_out() -> None:
    pairing_id = uuid.uuid4()

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "pairing_id": str(pairing_id),
                "status": "pending",
                "worker_id": None,
                "worker_credential": None,
            },
        )

    client = PairingApiClient(
        core_url="https://core.example.com",
        polling_interval_seconds=0.01,
        approval_timeout_seconds=0.02,
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://core.example.com",
        ),
    )
    with pytest.raises(PairingAgentError) as exc_info:
        await client.wait_for_terminal_pairing_state(
            pairing_id=pairing_id,
            bootstrap_secret="bootstrap-secret",
        )
    await client.close()

    assert exc_info.value.code is PairingErrorCode.PAIRING_TIMEOUT


@pytest.mark.asyncio
async def test_pairing_session_stores_credential_on_approval() -> None:
    pairing_id = uuid.uuid4()
    worker_id = uuid.uuid4()
    responses = [
        httpx.Response(
            200,
            json={
                "pairing_id": str(pairing_id),
                "bootstrap_secret": "bootstrap-secret",
                "status": "pending",
            },
        ),
        httpx.Response(
            200,
            json={
                "pairing_id": str(pairing_id),
                "status": "approved",
                "worker_id": str(worker_id),
                "worker_credential": "worker-secret",
            },
        ),
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    client = PairingApiClient(
        core_url="https://core.example.com",
        polling_interval_seconds=0.01,
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://core.example.com",
        ),
    )
    store = InMemoryCredentialStore()
    service = PairingSessionService(api_client=client, credential_store=store)

    result = await service.pair_worker(
        PairingClaimRequest(
            core_url="https://core.example.com",
            pairing_code="PAIR-1234",
            display_name="M5 Primary",
            reported_capabilities=["docker"],
        ),
        profile_id="primary",
        device_identity_metadata={"device": "m5"},
    )
    await client.close()

    assert result.state is PairingSessionState.CREDENTIAL_STORED
    assert store.load_worker_identity("primary").credential_value() == "worker-secret"


@pytest.mark.asyncio
async def test_pairing_session_duplicate_claim_is_blocked() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "pairing_id": str(uuid.uuid4()),
                "bootstrap_secret": "bootstrap-secret",
                "status": "pending",
            },
        )

    client = PairingApiClient(
        core_url="https://core.example.com",
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://core.example.com",
        ),
    )
    service = PairingSessionService(
        api_client=client,
        credential_store=InMemoryCredentialStore(),
    )
    service._claim_started = True

    with pytest.raises(PairingAgentError) as exc_info:
        await service.pair_worker(
            PairingClaimRequest(
                core_url="https://core.example.com",
                pairing_code="PAIR-1234",
                display_name="M5 Primary",
            ),
            profile_id="primary",
            device_identity_metadata={},
        )
    await client.close()

    assert exc_info.value.code is PairingErrorCode.AUTH_ERROR


@pytest.mark.asyncio
async def test_pairing_session_returns_cancelled_state() -> None:
    pairing_id = uuid.uuid4()

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "pairing_id": str(pairing_id),
                "bootstrap_secret": "bootstrap-secret",
                "status": "pending",
            },
        )

    client = PairingApiClient(
        core_url="https://core.example.com",
        polling_interval_seconds=0.1,
        approval_timeout_seconds=5.0,
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://core.example.com",
        ),
    )
    service = PairingSessionService(
        api_client=client,
        credential_store=InMemoryCredentialStore(),
    )
    cancellation_event = asyncio.Event()
    cancellation_event.set()

    result = await service.pair_worker(
        PairingClaimRequest(
            core_url="https://core.example.com",
            pairing_code="PAIR-1234",
            display_name="M5 Primary",
        ),
        profile_id="primary",
        device_identity_metadata={},
        cancellation_event=cancellation_event,
    )
    await client.close()

    assert result.state is PairingSessionState.CANCELLED


def test_secret_models_do_not_leak_in_repr() -> None:
    request = PairingClaimRequest(
        core_url="https://core.example.com",
        pairing_code="PAIR-1234",
        display_name="M5 Primary",
    )
    identity = build_stored_worker_identity(
        profile_id="primary",
        core_url="https://core.example.com",
        worker_id=str(uuid.uuid4()),
        worker_bearer_credential="worker-secret",
        display_name="M5 Primary",
        device_identity_metadata={},
    )

    assert "PAIR-1234" not in repr(request)
    assert "worker-secret" not in repr(identity)


def test_pairing_error_public_model_is_redacted() -> None:
    error = PairingAgentError(
        code=PairingErrorCode.AUTH_ERROR,
        message="pairing bootstrap authentication failed",
    )

    payload = json.dumps(error.to_public_model().model_dump(mode="json"))

    assert "bootstrap-secret" not in payload
    assert "worker-secret" not in payload


def test_redact_command_argv_masks_home_and_secret() -> None:
    redacted = redact_command_argv(
        [
            "security",
            "add-generic-password",
            "-w",
            "worker-secret",
            "-a",
            "/Users/tester/profile",
        ],
        home_directory=Path("/Users/tester"),
    )

    assert "worker-secret" not in redacted
    assert "<home>" in redacted[5]


def test_pairing_cli_in_memory_success(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fake_pair_worker(*args: object, **kwargs: object) -> object:
        del args, kwargs
        return PairingSessionResult(
            state=PairingSessionState.CREDENTIAL_STORED,
            short_summary="ok",
        )

    class FakeService:
        async def pair_worker(self, *args: object, **kwargs: object) -> object:
            return await fake_pair_worker(*args, **kwargs)

    class FakeClient:
        async def close(self) -> None:
            return None

    monkeypatch.setattr(pairing_cli_main, "PairingApiClient", lambda **kwargs: FakeClient())
    monkeypatch.setattr(
        pairing_cli_main,
        "PairingSessionService",
        lambda api_client, credential_store: FakeService(),
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker-agent-pairing",
            "--core-url",
            "https://core.example.com",
            "--pairing-code",
            "PAIR-1234",
            "--display-name",
            "M5 Primary",
            "--in-memory-store",
        ],
    )

    pairing_cli_main.main()

    assert json.loads(capsys.readouterr().out)["state"] == "credential_stored"
