from __future__ import annotations

import argparse
from pathlib import Path

from personal_ai_os.worker_agent.diagnostics import (
    CLI_EXIT_BLOCKING_CHECKS,
    CLI_EXIT_INTERNAL_FAILURE,
    CLI_EXIT_OK,
    DiagnosticsConfig,
    collect_diagnostics_snapshot,
    render_snapshot_json,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker Agent diagnostics CLI")
    parser.add_argument("--core-url", dest="core_url")
    parser.add_argument("--sandbox-image-reference", dest="sandbox_image_reference")
    parser.add_argument("--pretty", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--local-development", action="store_true")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        snapshot = collect_diagnostics_snapshot(
            DiagnosticsConfig(
                core_url=args.core_url,
                sandbox_image_reference=args.sandbox_image_reference,
                allow_insecure_local_core=bool(args.local_development),
            )
        )
        rendered = render_snapshot_json(snapshot, pretty=bool(args.pretty))
    except Exception as exc:
        print('{"error":"internal_diagnostic_failure"}')
        raise SystemExit(CLI_EXIT_INTERNAL_FAILURE) from exc

    if args.output is not None:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    raise SystemExit(CLI_EXIT_OK if not snapshot.blocking_check_ids else CLI_EXIT_BLOCKING_CHECKS)


if __name__ == "__main__":
    main()
