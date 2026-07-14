# Threat Model

## Scope

This threat model covers the initial vertical slice:

- Cloud control plane
- Worker enrollment placeholder
- Worker registry
- Heartbeat
- PostgreSQL-backed job queue
- Job leasing
- Echo job execution
- Job result submission

The focus is not completeness. The goal is to identify the earliest high-value failure modes and define initial mitigations that must shape implementation.

## Threats

### 1. Stolen worker token

Risk:
An attacker who obtains a valid worker token may impersonate a worker, claim jobs, or submit fraudulent results.

Initial mitigations:

- Use scoped worker credentials, not broad system credentials
- Store token hashes server-side when possible
- Support token rotation and revocation
- Bind worker identity, trust level, and allowed job types to the authenticated principal
- Record last-seen metadata and suspicious worker behavior

### 2. Fake worker enrollment

Risk:
An unauthorized machine could attempt to enroll itself as a trusted worker.

Initial mitigations:

- Enrollment starts in `pending_approval`
- Use short-lived pairing codes or equivalent one-time bootstrap secrets
- Require explicit operator approval before activation
- Record enrollment provenance such as claimed hostname and capabilities

### 3. Job payload manipulation

Risk:
An attacker or faulty component may alter job payloads before execution or result submission.

Initial mitigations:

- Validate payloads against typed schemas
- Keep authoritative job definitions in the control plane
- Reject result submissions that do not match the active lease and expected attempt
- Avoid trusting worker-echoed copies of original payloads as authoritative state

### 4. Replay attack

Risk:
Captured enrollment, lease, heartbeat, or result submission messages could be replayed to create false state transitions.

Initial mitigations:

- Use authenticated transport
- Use idempotency keys or request identifiers where appropriate
- Require lease identifiers and active-attempt matching for job completion
- Expire pairing codes, tokens, and leases

### 5. Lease duplication

Risk:
Two workers could believe they hold the same job lease and execute the same work concurrently.

Initial mitigations:

- Use transactional, concurrency-safe claim logic
- Separate jobs from job attempts
- Ensure only one active lease exists per leaseable job attempt
- Enforce state transition validation in domain logic

### 6. Secret leakage

Risk:
Secrets could leak through logs, payload storage, artifacts, or worker output.

Initial mitigations:

- Minimize secret issuance
- Scope secret access per job and keep it temporary
- Redact sensitive values from logs
- Do not log full sensitive job payloads
- Keep `.env.example` limited to placeholders only

### 7. Malicious generated code

Risk:
Generated code may behave destructively, exfiltrate data, or attempt privilege escalation.

Initial mitigations:

- Do not execute arbitrary generated code on the host
- Restrict execution to isolated worker workspaces
- Keep generated modules outside the core kernel
- Require approval for dangerous future capabilities

### 8. Worker host escape

Risk:
Job execution may break isolation and affect the worker host or neighboring workloads.

Initial mitigations:

- Use isolated execution boundaries for jobs
- Do not mount the Docker socket into job containers
- Keep worker permissions minimal
- Treat the worker as an execution plane, not a policy plane

### 9. Unauthorized approval reuse

Risk:
A previously granted approval could be reused for a different action than the one originally approved.

Initial mitigations:

- Bind approvals to explicit action type, resource, scope, and time window
- Require re-approval when the requested action materially changes
- Record approval audit metadata

### 10. Sensitive data in logs

Risk:
Logs may expose pairing codes, secrets, access tokens, or payload contents.

Initial mitigations:

- Use structured logging with redaction rules
- Avoid logging full sensitive payloads
- Treat logs as potentially reviewable and exportable
- Add tests for redaction behavior where practical

## Security Posture for the MVP

The MVP should prefer explicit denial over implicit trust.

If the system cannot confidently determine whether a worker, job transition, approval, or secret access is valid, the default behavior should be to reject the action and log the reason safely.

## Deferred Areas

This document does not yet cover:

- Multi-tenant isolation
- Prompt injection against future model routers
- Advanced secret broker design
- Supply-chain risks for plugin ecosystems
- Browser or desktop tool integrations

These will need dedicated updates once those capabilities enter scope.
