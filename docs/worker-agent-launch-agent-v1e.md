# Worker Agent LaunchAgent V1E

Worker Agent LaunchAgent V1E adds explicit, user-controlled macOS LaunchAgent management around the existing V1D supervisor.

## Process hierarchy

```text
launchd
  └── worker agent supervisor
        └── apps.worker_agent.main
```

The LaunchAgent owns only the supervisor process. The supervisor continues to own worker restart and backoff behavior.

## Explicit installation boundary

- Nothing installs automatically on import, pairing, diagnostics, or profile creation.
- Install, start, stop, restart, repair, and uninstall happen only through explicit commands.
- V1E uses a per-user LaunchAgent, never a root LaunchDaemon.

## Label and paths

- Label: `com.personal-ai-os.worker-agent`
- Plist: `~/Library/LaunchAgents/com.personal-ai-os.worker-agent.plist`
- Runtime directory: `~/.local/state/personal-ai-os`
- Logs:
  - `~/.local/state/personal-ai-os/logs/worker-agent-supervisor.stdout.log`
  - `~/.local/state/personal-ai-os/logs/worker-agent-supervisor.stderr.log`

## Interpreter strategy

V1E records the current absolute Python interpreter and the repository working directory into the plist after validation. This is a development-stage strategy only. A future packaged desktop build should replace it with an application-owned runtime.

## ProgramArguments and secret boundary

ProgramArguments are an argv array equivalent to:

```text
<absolute-python> -m apps.worker_agent_supervisor.main --runtime-dir <runtime-dir> run --profile <profile-id>
```

The plist never stores:

- worker credentials
- pairing/bootstrap secrets
- admin tokens
- full environment mappings

## Restart ownership

- launchd may restart the supervisor process if it crashes
- the V1D supervisor continues to own worker subprocess restart policy
- explicit stop uses IPC-first shutdown and `launchctl bootout` so stop remains predictable

## Operations

- `install --profile PROFILE_ID`
- `install --profile PROFILE_ID --start`
- `status`
- `start`
- `stop`
- `restart`
- `repair --profile PROFILE_ID`
- `uninstall`
- `render --profile PROFILE_ID`

## Status states

- `not_installed`
- `installed_not_loaded`
- `loaded_stopped`
- `running`
- `degraded`
- `invalid_configuration`
- `permission_error`
- `unavailable`

## IPC-first shutdown

Before stop or restart, V1E attempts supervisor IPC shutdown first. It then uses `launchctl bootout` as ownership control and fallback.

## Filesystem permissions

- plist writes are atomic
- plist permissions are restrictive
- symlinked plist paths or parent directories are rejected
- log and runtime directories remain user-owned paths only

## Logs

LaunchAgent stdout/stderr paths are non-secret, application-owned files. The supervisor still performs log redaction, but launchd-managed files should still be treated as operational logs, not as secret stores.

## Profile pinning and repair

The installed LaunchAgent references one explicit profile ID. Changing the default profile does not mutate the installed plist. Use `repair --profile PROFILE_ID` to re-pin configuration explicitly.

## Non-macOS behavior

Library imports remain safe on non-macOS platforms. Operations return `UNSUPPORTED_PLATFORM`.

## Manual smoke commands

```bash
uv run python -m apps.worker_agent_launch_agent.main render --profile PROFILE_ID
uv run python -m apps.worker_agent_launch_agent.main install --profile PROFILE_ID
uv run python -m apps.worker_agent_launch_agent.main status
uv run python -m apps.worker_agent_launch_agent.main start
uv run python -m apps.worker_agent_supervisor.main status
uv run python -m apps.worker_agent_launch_agent.main stop
uv run python -m apps.worker_agent_launch_agent.main uninstall
```

V1E does not install or start automatically.
