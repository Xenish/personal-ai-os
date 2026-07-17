from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from personal_ai_os.worker_agent.pairing import InMemoryCredentialStore, KeychainCredentialStore
from personal_ai_os.worker_agent.pairing.probes import CommandRunner
from personal_ai_os.worker_agent.profiles import WorkerProfileManager
from personal_ai_os.worker_agent.supervisor import (
    IpcCommand,
    IpcRequest,
    SupervisorConfiguration,
    SupervisorError,
    UnixSocketSupervisorClient,
    WorkerSupervisor,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker Agent supervisor CLI")
    parser.add_argument("--runtime-dir", default=str(Path.home() / ".local/state/personal-ai-os"))
    parser.add_argument("--in-memory-store", action="store_true")
    parser.add_argument("--pretty", action="store_true")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run")
    run_parser.add_argument("--profile")

    for command_name in ("status", "start", "stop", "restart", "shutdown"):
        command_parser = subparsers.add_parser(command_name)
        if command_name == "start":
            command_parser.add_argument("--profile")
    subparsers.add_parser("disable-restarts")
    subparsers.add_parser("enable-restarts")
    return parser


async def _main() -> None:
    args = build_parser().parse_args()
    runtime_dir = Path(args.runtime_dir).expanduser()
    configuration = SupervisorConfiguration(
        profile_id=getattr(args, "profile", None),
        runtime_directory=str(runtime_dir),
        socket_path=str(runtime_dir / "worker-supervisor.sock"),
        lock_path=str(runtime_dir / "worker-supervisor.lock"),
    )
    if args.command == "run":
        store = (
            InMemoryCredentialStore()
            if args.in_memory_store
            else KeychainCredentialStore(command_runner=CommandRunner())
        )
        manager = WorkerProfileManager(
            credential_store=store,
            parent_environment={},
        )
        supervisor = WorkerSupervisor(
            profile_manager=manager,
            configuration=configuration,
        )
        await supervisor.run(profile_id=args.profile)
        return
    client = UnixSocketSupervisorClient(
        socket_path=Path(configuration.socket_path),
        response_limit_bytes=configuration.ipc_max_response_bytes,
    )
    command_map = {
        "status": IpcCommand.STATUS,
        "start": IpcCommand.START,
        "stop": IpcCommand.STOP,
        "restart": IpcCommand.RESTART,
        "disable-restarts": IpcCommand.DISABLE_RESTARTS,
        "enable-restarts": IpcCommand.ENABLE_RESTARTS,
        "shutdown": IpcCommand.SHUTDOWN,
    }
    try:
        response = await client.send(
            IpcRequest(
                schema_version=configuration.ipc_schema_version,
                command=command_map[args.command],
                profile_id=getattr(args, "profile", None),
            )
        )
    except SupervisorError as exc:
        if args.command == "status" and exc.code in {
            "IPC_SOCKET_MISSING",
            "IPC_CONNECTION_REFUSED",
            "IPC_CONNECTION_RESET",
            "IPC_TIMEOUT",
            "IPC_UNAVAILABLE",
        }:
            payload = {
                "ok": False,
                "result": {"state": "stopped"},
                "error": {"code": exc.code, "message": exc.message},
            }
            print(json.dumps(payload, indent=2 if args.pretty else None))
            return
        raise
    print(json.dumps(response.model_dump(mode="json"), indent=2 if args.pretty else None))


def main() -> None:
    try:
        asyncio.run(_main())
    except SupervisorError as exc:
        print(json.dumps(exc.to_public_model().model_dump(mode="json")))
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
