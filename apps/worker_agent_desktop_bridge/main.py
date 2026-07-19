from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from personal_ai_os.worker_agent.desktop_bridge import DesktopBridgeService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker Agent desktop bridge CLI")
    parser.add_argument("--pretty", action="store_true")
    parser.add_argument("--runtime-dir", default=str(Path.home() / ".local/state/personal-ai-os"))
    parser.add_argument("--profile")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in (
        "status",
        "refresh",
        "start",
        "stop",
        "restart",
        "run-diagnostics",
        "list-profiles",
    ):
        subparsers.add_parser(command)
    return parser


async def _main() -> None:
    args = build_parser().parse_args()
    service = DesktopBridgeService(
        runtime_dir=Path(args.runtime_dir),
        explicit_profile_id=args.profile,
    )
    payload: Any
    if args.command == "status":
        payload = (await service.get_status()).model_dump(mode="json")
    elif args.command == "refresh":
        payload = (await service.refresh()).model_dump(mode="json")
    elif args.command == "start":
        payload = (await service.start()).model_dump(mode="json")
    elif args.command == "stop":
        payload = (await service.stop()).model_dump(mode="json")
    elif args.command == "restart":
        payload = (await service.restart()).model_dump(mode="json")
    elif args.command == "run-diagnostics":
        payload = (await service.run_diagnostics()).model_dump(mode="json")
    elif args.command == "list-profiles":
        payload = [item.model_dump(mode="json") for item in await service.list_profiles()]
    else:
        raise RuntimeError(f"unsupported command: {args.command}")
    print(json.dumps(payload, indent=2 if args.pretty else None, sort_keys=True))


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
