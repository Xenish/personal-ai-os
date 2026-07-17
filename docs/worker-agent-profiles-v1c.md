# Worker Agent Profiles and Runtime Bridge V1C

Worker Agent Profiles V1C adds a UI-independent bridge between securely stored worker identities and the existing `apps.worker_agent.main` runtime.

## Scope

- V1C manages local worker profiles without changing Core APIs.
- V1C does not start worker processes automatically.
- V1C does not perform Core-side revoke operations.
- V1C does not import or modify legacy plaintext env files.

## Profile lifecycle

- Pairing stores worker identity material in the existing V1B credential store.
- V1C lists stored profiles, resolves a default profile, and can build a runtime launch configuration for a selected profile.
- Local delete and reset remove only local identity material and local non-secret metadata.

## Secure-store ownership

- Secrets remain in the V1B credential store.
- The runtime bearer token is fetched only when a launch configuration is built.
- The bearer token stays memory-only and is never written to `.env`, temp files, or profile metadata.

## Default profile

- The default profile selection is stored in a local metadata file under `~/.config/personal-ai-os/worker-agent-profiles-v1c.json`.
- The metadata file contains only non-secret state.
- If no default profile is configured, launch-by-default fails with `DEFAULT_PROFILE_NOT_SET`.

## Runtime environment allowlist

Parent environment inheritance is minimal and allowlisted:

- `PATH`
- `HOME`
- `TMPDIR`
- `LANG`
- `LC_ALL`
- `SSL_CERT_FILE`
- `SSL_CERT_DIR`
- `PYTHONPATH`
- `VIRTUAL_ENV`

The launch bridge never inherits `ADMIN_API_TOKEN`, provider API keys, AWS credentials, GitHub tokens, or legacy worker bearer token values unless a future implementation explicitly adds them after review.

## Secret and non-secret configuration split

- Secret values:
  - `WORKER_BEARER_TOKEN`
- Non-secret values:
  - `CORE_API_BASE_URL`
  - `WORKER_ID`
  - optional runtime configuration such as `SANDBOX_IMAGE_REFERENCE` and `SANDBOX_WORKSPACE_ROOT`

Optional runtime configuration is typed and validated before environment construction. Arbitrary environment pass-through is not supported.

## Delete and reset semantics

- `delete_profile` removes only the selected secure credential and matching local metadata.
- `reset_local_worker_identity` requires explicit confirmation.
- Both operations leave the Core worker registered until an operator revokes it separately.

## Legacy env behavior

- V1C detects `~/.config/personal-ai-os/m5-staging-worker.env`.
- Detection does not parse secret contents.
- Detection does not import, delete, or modify the file.
- Symlinked legacy files are reported as a security warning and marked non-migratable in V1C.

## Future V1D supervisor contract

`RuntimeLaunchConfiguration` is the narrow contract for a future background supervisor:

- selected profile ID
- command and entrypoint
- cwd
- redacted environment summary
- private subprocess environment
- graceful shutdown timeout
- restart eligibility metadata

The future supervisor should resolve credentials locally from the secure store and must not receive plaintext credentials over local IPC.
