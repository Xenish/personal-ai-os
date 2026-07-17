# Worker Agent Diagnostics V1

Worker Agent Diagnostics V1 is a reusable local library that inspects machine readiness for the future desktop worker application.

## Categories

- `system`: operating system, architecture, CPU, memory, disk
- `runtime`: Python, Docker CLI, Docker daemon
- `network`: Core URL reachability, Tailscale
- `sandbox`: immutable sandbox image presence
- `hardware`: Metal
- `optional_tool`: FFmpeg, Ollama, LibreOffice, ImageMagick, Ghostscript

## Statuses and Severities

Statuses:

- `installed`
- `missing`
- `incompatible`
- `unavailable`
- `optional`
- `approval_required`
- `unknown`
- `error`

Severities:

- `info`
- `warning`
- `error`
- `blocking`

Only `blocking` checks affect the CLI exit code.

## Capability Derivation

Detected capabilities are derived locally and reported as `detected_capabilities`.

- Healthy Docker CLI and daemon produce `docker`
- Healthy Docker plus a valid local sandbox image produce `python_script_v1`
- Architecture produces `arch:*`
- Memory produces `memory_class:*`
- Metal produces `metal`
- Optional tools produce `tool:*`

Detected capabilities are not approved capabilities. Operator approval in the Core remains authoritative.

## Bundled vs External Dependencies

The diagnostics library treats Python/runtime components as bundled-facing checks and treats Docker, Tailscale, and optional tools as external dependencies.

The library never installs dependencies, never uses `sudo`, and never pulls sandbox images automatically.

## Privacy and Redaction

Public JSON output is redacted:

- token-like strings are masked
- URL userinfo is removed
- URL query strings are redacted
- home-directory absolute paths are removed or replaced
- raw environment dumps are never emitted

The CLI is intended for development and support collection. The future desktop UI will consume the same library through a bundled Python subprocess or a later internal wrapper.

## Development CLI

```bash
uv run python -m apps.worker_agent_diagnostics.main --pretty
```

Optional flags:

- `--core-url`
- `--sandbox-image-reference`
- `--output`
- `--local-development`
