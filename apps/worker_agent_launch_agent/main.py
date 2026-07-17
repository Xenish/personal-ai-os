from __future__ import annotations

import argparse
import json
from pathlib import Path

from personal_ai_os.worker_agent.launch_agent import (
    LaunchAgentError,
    WorkerAgentLaunchAgentManager,
)
from personal_ai_os.worker_agent.pairing import InMemoryCredentialStore, KeychainCredentialStore
from personal_ai_os.worker_agent.pairing.probes import CommandRunner
from personal_ai_os.worker_agent.profiles import WorkerProfileManager


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker Agent LaunchAgent CLI")
    parser.add_argument("--runtime-dir", default=str(Path.home() / ".local/state/personal-ai-os"))
    parser.add_argument("--in-memory-store", action="store_true")
    parser.add_argument("--pretty", action="store_true")
    subparsers = parser.add_subparsers(dest="command", required=True)

    render = subparsers.add_parser("render")
    render.add_argument("--profile", required=True)

    install = subparsers.add_parser("install")
    install.add_argument("--profile", required=True)
    install.add_argument("--start", action="store_true")
    install.add_argument("--replace", action="store_true")

    status = subparsers.add_parser("status")
    status.add_argument("--json", action="store_true")

    start = subparsers.add_parser("start")
    start.add_argument("--profile")

    stop = subparsers.add_parser("stop")
    stop.add_argument("--profile")

    restart = subparsers.add_parser("restart")
    restart.add_argument("--profile")

    repair = subparsers.add_parser("repair")
    repair.add_argument("--profile", required=True)
    repair.add_argument("--start", action="store_true")

    subparsers.add_parser("uninstall")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    store = (
        InMemoryCredentialStore()
        if args.in_memory_store
        else KeychainCredentialStore(command_runner=CommandRunner())
    )
    manager = WorkerAgentLaunchAgentManager(
        profile_manager=WorkerProfileManager(
            credential_store=store,
            parent_environment={},
        ),
        runtime_directory=Path(args.runtime_dir).expanduser(),
    )
    try:
        if args.command == "render":
            payload: object = manager.render_plist(profile_id=args.profile)
        elif args.command == "install":
            payload = manager.install(
                profile_id=args.profile,
                start=bool(args.start),
                replace=bool(args.replace),
            ).model_dump(mode="json")
        elif args.command == "status":
            payload = manager.get_status().model_dump(mode="json")
        elif args.command == "start":
            payload = manager.start(profile_id=args.profile).model_dump(mode="json")
        elif args.command == "stop":
            payload = manager.stop(profile_id=args.profile).model_dump(mode="json")
        elif args.command == "restart":
            payload = manager.restart(profile_id=args.profile).model_dump(mode="json")
        elif args.command == "repair":
            payload = manager.repair(
                profile_id=args.profile,
                start=bool(args.start),
            ).model_dump(mode="json")
        elif args.command == "uninstall":
            payload = manager.uninstall().model_dump(mode="json")
        else:
            raise RuntimeError(f"unsupported command: {args.command}")
        if isinstance(payload, str):
            print(payload)
        else:
            print(json.dumps(payload, indent=2 if args.pretty else None, sort_keys=True))
    except LaunchAgentError as exc:
        print(json.dumps(exc.to_public_model().model_dump(mode="json"), sort_keys=True))
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
