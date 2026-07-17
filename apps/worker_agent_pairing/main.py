from __future__ import annotations

import argparse
import asyncio
import json

from personal_ai_os.worker_agent.pairing import (
    InMemoryCredentialStore,
    KeychainCredentialStore,
    PairingAgentError,
    PairingApiClient,
    PairingClaimRequest,
    PairingSessionService,
)
from personal_ai_os.worker_agent.pairing.probes import CommandRunner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker Agent pairing CLI")
    parser.add_argument("--core-url", required=True)
    parser.add_argument("--pairing-code", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--capability", action="append", default=[])
    parser.add_argument("--agent-version")
    parser.add_argument("--public-key")
    parser.add_argument("--profile-id", default="default")
    parser.add_argument("--local-development", action="store_true")
    parser.add_argument("--in-memory-store", action="store_true")
    parser.add_argument("--pretty", action="store_true")
    return parser


async def _main() -> None:
    args = build_parser().parse_args()
    api_client = PairingApiClient(
        core_url=args.core_url,
        allow_insecure_local_core=bool(args.local_development),
    )
    store = (
        InMemoryCredentialStore()
        if args.in_memory_store
        else KeychainCredentialStore(command_runner=CommandRunner())
    )
    service = PairingSessionService(api_client=api_client, credential_store=store)
    try:
        result = await service.pair_worker(
            PairingClaimRequest(
                core_url=args.core_url,
                pairing_code=args.pairing_code,
                display_name=args.display_name,
                reported_capabilities=list(args.capability),
                agent_version=args.agent_version,
                public_key=args.public_key,
            ),
            profile_id=args.profile_id,
            device_identity_metadata={"cli": "worker_agent_pairing"},
        )
        print(json.dumps(result.model_dump(mode="json"), indent=2 if args.pretty else None))
    except PairingAgentError as exc:
        print(json.dumps(exc.to_public_model().model_dump(mode="json")))
        raise SystemExit(1) from exc
    finally:
        await api_client.close()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
