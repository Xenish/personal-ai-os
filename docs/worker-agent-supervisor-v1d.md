# Worker Agent Supervisor V1D

Worker Agent Supervisor V1D is a UI-independent local supervisor that starts and controls the existing `apps.worker_agent.main` worker process.

## Architecture

- The supervisor resolves a worker profile through `WorkerProfileManager`.
- It builds a V1C `RuntimeLaunchConfiguration`.
- It launches the worker as a separate subprocess.
- It monitors process exit, bounded child logs, and restart policy.
- It exposes a local Unix domain socket IPC contract for control commands.

V1D does not embed worker logic, does not reimplement polling or heartbeat behavior, and does not install automatic startup.

## State machine

States:

- `stopped`
- `starting`
- `running`
- `stopping`
- `restarting`
- `backoff`
- `crashed`
- `failed`
- `disabled`

## Process boundary

- Entrypoint remains `python -m apps.worker_agent.main`.
- Credentials remain only in the private child environment and supervisor memory.
- No credentials are written to argv, files, or public status output.

## Readiness policy

The current worker runtime does not expose a dedicated local readiness handshake. V1D therefore treats the child as ready after a configurable startup grace period if the process is still alive.

## Restart policy

- Default initial delay: `1s`
- Multiplier: `2x`
- Max delay: `60s`
- Max consecutive attempts: `5`
- Stable-running reset window: `5 minutes`

Intentional stop disables restart for that exit. Unexpected exit schedules bounded restart until the limit is reached.

## Graceful shutdown

- Supervisor sends `SIGTERM`
- Waits for the configured graceful timeout
- Sends `SIGKILL` only if needed
- Reaps the child before returning

## IPC protocol

- Unix domain socket only
- One JSON request / one JSON response per connection
- Versioned by `schema_version`
- Commands:
  - `status`
  - `start`
  - `stop`
  - `restart`
  - `disable_restarts`
  - `enable_restarts`
  - `shutdown`

## Socket and lock locations

Default runtime directory:

- `~/.local/state/personal-ai-os`

Default files:

- `worker-supervisor.sock`
- `worker-supervisor.lock`

Paths must not be symlinked.

## Logging and redaction

- Child output is redacted before entering public log tail storage.
- Logs are retained only in bounded in-memory tails.
- Public status exposes only redacted command summary and safe process metadata.

## Intentional stop versus crash

- Intentional stop: no restart
- Unexpected exit: bounded restart/backoff
- Restart-disabled mode keeps state available without automatic restart

## Manual startup

Run the supervisor explicitly:

```bash
uv run python -m apps.worker_agent_supervisor.main run --profile PROFILE_ID
```

V1D does not install or configure LaunchAgent or any automatic startup behavior.
