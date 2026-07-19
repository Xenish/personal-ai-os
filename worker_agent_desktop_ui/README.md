# Worker Agent Desktop UI

Thin macOS desktop UI for the existing Worker Agent desktop bridge.

## Development

From the repository root on Saturday, July 18, 2026:

```bash
cd worker_agent_desktop_ui
npm install
npm run dev
```

Run the Tauri shell against the local repository:

```bash
cd worker_agent_desktop_ui
PERSONAL_AI_OS_DESKTOP_UI_RUNTIME_DIR="$HOME/.local/state/personal-ai-os" \
PERSONAL_AI_OS_DESKTOP_UI_PYTHON="../.venv/bin/python" \
npm run tauri:dev
```

Expected local profile: `macbook-air-3`.

The Tauri boundary resolves Python as:

1. `PERSONAL_AI_OS_DESKTOP_UI_PYTHON` when explicitly set
2. `<repo>/.venv/bin/python`

It does not persist a Homebrew Cellar path.

## Frontend validation

```bash
cd worker_agent_desktop_ui
npm test
npm run typecheck
npm run lint
npm run format:check
```

## Rust validation

```bash
cd worker_agent_desktop_ui/src-tauri
cargo fmt --check
cargo test
cargo check
```
