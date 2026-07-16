# Docker Sandbox Executor V1

## Status

This document describes `DockerSandboxExecutor` V1.

Isolation level: `1`

This executor is intended for approved offline workloads executed by workers.
It is not a general-purpose container runner and it does not accept caller-provided
Docker flags.

## Threat Boundary

The executor creates a bounded execution environment for worker-side job code.

It protects against:

- Accidental writes to the worker host filesystem outside the sandbox output root
- Accidental network use by offline workloads
- Accidental privilege expansion through Linux capabilities
- Host environment variable inheritance into the sandboxed process
- Direct writes to the container root filesystem
- Common operator mistakes such as mounting the home directory or Docker socket

It does not protect against:

- All kernel or container runtime escape vulnerabilities
- Malicious code with a novel container breakout technique
- Supply-chain issues inside the selected container image
- Side channels or denial-of-service beyond the configured resource limits
- High-assurance hostile-code isolation requirements

This is why the executor is documented as isolation level 1 and why the long-term
migration path is a microVM-based executor.

## Execution Profile

V1 implements exactly one backend-controlled profile:

- `python-safe-offline-v1`

The worker integration layer generates the execution request. Job payloads do not
choose the image, mounts, Docker flags, network mode, or privilege model.

## Enforced Isolation Controls

The Docker execution profile enforces:

- `--network none`
- `--read-only`
- non-root container user
- `--cap-drop ALL`
- `--security-opt no-new-privileges`
- Docker's default seccomp profile
- memory limit
- CPU limit
- PID limit
- timeout enforced by the worker outside the container
- limited `tmpfs` mounted at `/tmp`
- read-only bind mount for sandbox input
- read-write bind mount for sandbox output
- no host home mount
- no Docker socket mount
- no `--privileged`
- no host PID namespace
- no host IPC namespace
- no host network namespace
- no inherited host environment variables
- no arbitrary caller-provided volume mounts

## Why Network Is Deny-All

The V1 executor is for approved offline workloads.

`--network none` removes an entire class of data exfiltration, unexpected dependency
fetching, and nondeterministic behavior. It also keeps future approval decisions
clear: if a workload needs network access, that must be introduced as a separate
profile with its own threat review and approval policy.

## Why Images Are Digest-Pinned

Mutable tags such as `python:latest` are operationally convenient but unsafe for
reproducibility and policy review.

Digest-pinned image references:

- make the execution environment auditable
- reduce surprise upgrades
- support reproducible debugging
- narrow supply-chain drift between review and execution

For non-test execution, V1 requires either `repository@sha256:<digest>` or a local
Docker image id in the form `sha256:<image-id>`.

The local image id form exists for operator-built worker images that are loaded into
the worker's Docker daemon without a registry push. It remains immutable and must be
produced from a real local build, never a placeholder or invented digest.

## Why Docker Socket Mounting Is Forbidden

Mounting `/var/run/docker.sock` into the sandbox would effectively hand container
management authority to the executed code. That would collapse the worker trust
boundary and allow the sandboxed process to create privileged sibling containers or
inspect host resources. V1 forbids this completely.

## Workspace Lifecycle

Each execution gets a fresh private workspace under the configured workspace root:

```text
workspace/
  input/
  output/
```

Rules:

- workspace names are opaque and server-generated
- input content is copied into the private workspace
- symlinks in input are rejected
- only `output/` is writable and persistent after execution
- output files are copied into the caller-provided collection root after validation
- output paths may not escape the configured output root
- the private workspace is deleted after success, failure, timeout, or cancellation

The executor only returns output metadata. Artifact upload remains a separate worker
integration responsibility.

## Docker Availability and Preflight

V1 provides a preflight operation that checks:

- Docker CLI availability
- Docker daemon responsiveness
- image reference policy compliance
- local image inspect success

The executor does not pull images automatically during job execution. Image
provisioning is an administrative step.

## Future Migration Path

If the system later needs stronger hostile-code isolation, the intended next step is
a microVM executor, such as Firecracker-backed workloads or an equivalent VM
boundary. The current `SandboxExecutor` abstraction exists so the worker integration
can switch execution backends without changing job payload contracts.
