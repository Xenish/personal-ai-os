from __future__ import annotations

import argparse
import json

from personal_ai_os.worker_agent.pairing import InMemoryCredentialStore, KeychainCredentialStore
from personal_ai_os.worker_agent.pairing.probes import CommandRunner
from personal_ai_os.worker_agent.profiles import (
    WorkerProfileError,
    WorkerProfileErrorCode,
    WorkerProfileManager,
    WorkerRuntimeConfiguration,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker Agent profile management CLI")
    parser.add_argument("--in-memory-store", action="store_true")
    parser.add_argument("--pretty", action="store_true")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list")

    show_parser = subparsers.add_parser("show")
    show_parser.add_argument("profile_id")

    set_default_parser = subparsers.add_parser("set-default")
    set_default_parser.add_argument("profile_id")

    check_launch_parser = subparsers.add_parser("check-launch")
    check_launch_parser.add_argument("profile_id")

    set_runtime_parser = subparsers.add_parser("set-runtime")
    set_runtime_parser.add_argument("profile_id")
    set_runtime_parser.add_argument("--sandbox-image-reference")
    set_runtime_parser.add_argument("--sandbox-workspace-root")
    set_runtime_parser.add_argument("--worker-heartbeat-interval-seconds", type=int)
    set_runtime_parser.add_argument("--worker-claim-min-interval-seconds", type=float)
    set_runtime_parser.add_argument("--worker-claim-max-interval-seconds", type=float)
    set_runtime_parser.add_argument("--job-lease-seconds", type=int)
    set_runtime_parser.add_argument("--job-lease-renew-interval-seconds", type=int)

    clear_runtime_parser = subparsers.add_parser("clear-runtime")
    clear_runtime_parser.add_argument("profile_id")

    delete_parser = subparsers.add_parser("delete")
    delete_parser.add_argument("profile_id")
    delete_parser.add_argument("--confirm", action="store_true")

    return parser


def main() -> None:
    args = build_parser().parse_args()
    store = (
        InMemoryCredentialStore()
        if args.in_memory_store
        else KeychainCredentialStore(command_runner=CommandRunner())
    )
    manager = WorkerProfileManager(credential_store=store, parent_environment={})
    try:
        if args.command == "list":
            payload: object = [item.model_dump(mode="json") for item in manager.list_profiles()]
        elif args.command == "show":
            payload = manager.get_profile(args.profile_id).model_dump(mode="json")
        elif args.command == "set-default":
            payload = manager.set_default_profile(args.profile_id).model_dump(mode="json")
        elif args.command == "check-launch":
            launch = manager.build_runtime_launch_configuration(args.profile_id)
            payload = launch.to_redacted_dict()
        elif args.command == "set-runtime":
            runtime_configuration = WorkerRuntimeConfiguration(
                sandbox_image_reference=args.sandbox_image_reference,
                sandbox_workspace_root=args.sandbox_workspace_root,
                worker_heartbeat_interval_seconds=args.worker_heartbeat_interval_seconds,
                worker_claim_min_interval_seconds=args.worker_claim_min_interval_seconds,
                worker_claim_max_interval_seconds=args.worker_claim_max_interval_seconds,
                job_lease_seconds=args.job_lease_seconds,
                job_lease_renew_interval_seconds=args.job_lease_renew_interval_seconds,
            )
            if not runtime_configuration.model_dump(exclude_none=True):
                raise WorkerProfileError(
                    code=WorkerProfileErrorCode.CREDENTIAL_INVALID,
                    message="set-runtime requires at least one runtime configuration field",
                )
            payload = manager.set_runtime_configuration(
                args.profile_id,
                runtime_configuration,
            ).model_dump(mode="json")
        elif args.command == "clear-runtime":
            payload = manager.clear_runtime_configuration(args.profile_id).model_dump(mode="json")
        elif args.command == "delete":
            if not args.confirm:
                raise WorkerProfileError(
                    code=WorkerProfileErrorCode.RESET_CONFIRMATION_REQUIRED,
                    message="delete requires --confirm",
                )
            payload = manager.delete_profile(args.profile_id).model_dump(mode="json")
        else:
            raise RuntimeError(f"unsupported command: {args.command}")
        print(json.dumps(payload, indent=2 if args.pretty else None, sort_keys=True))
    except WorkerProfileError as exc:
        print(json.dumps(exc.to_public_model().model_dump(mode="json"), sort_keys=True))
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
