# Worker Agent Pairing V1B

Worker Agent Pairing V1B adds a UI-independent pairing foundation for the future desktop worker.

## Scope

- secure credential-store abstraction
- macOS Keychain implementation
- in-memory test implementation
- typed pairing API client for the existing pairing protocol
- local pairing session orchestration

It does not add GUI, background supervision, LaunchAgent behavior, pairing protocol changes, or worker runtime start behavior.

## Preserved Protocol

V1B uses the current Core flow without adding endpoints:

1. claim pairing code
2. receive bootstrap secret
3. poll pairing status with `Authorization: Bearer <bootstrap secret>`
4. receive one-time worker credential only after approval
5. store the worker credential locally

## Secure Storage

Stored identity fields:

- Core URL
- worker ID
- worker bearer credential
- display name
- device identity metadata
- saved timestamp
- credential schema version

Security rules:

- worker bearer credentials are stored only in Keychain or injected test memory
- bootstrap secrets are never persisted
- pairing codes are not persisted after claim
- public error output is redacted

## Local States

- `not_started`
- `claiming`
- `pending_approval`
- `approved`
- `rejected`
- `expired`
- `cancelled`
- `failed`
- `credential_stored`

`credential_stored` is the only success state for a completed pairing session.

## Error Model

Stable local error codes include:

- `INVALID_CORE_URL`
- `INSECURE_CORE_URL`
- `PAIRING_CODE_INVALID`
- `PAIRING_EXPIRED`
- `PAIRING_REJECTED`
- `PAIRING_TIMEOUT`
- `CORE_UNREACHABLE`
- `TLS_ERROR`
- `AUTH_ERROR`
- `INVALID_PAIRING_RESPONSE`
- `CREDENTIAL_MISSING`
- `CREDENTIAL_STORE_UNAVAILABLE`
- `CREDENTIAL_STORE_WRITE_FAILED`
- `CREDENTIAL_STORE_READBACK_FAILED`
- `PAIRING_CANCELLED`

## Redaction

V1B reuses Worker Agent diagnostics redaction and adds command-argument redaction for Keychain operations.

The following must not appear in public logs or serialized errors:

- pairing code
- bootstrap secret
- worker credential
- raw Authorization header values
- URL userinfo
- query strings
- Keychain secret command arguments

## Development CLI

```bash
uv run python -m apps.worker_agent_pairing.main \
  --core-url https://core.example.com \
  --pairing-code XXXX-XXXX \
  --display-name "M5 Primary" \
  --capability docker
```

This CLI is development-oriented. The future desktop UI can call the same library through a bundled Python subprocess or a later wrapper.
