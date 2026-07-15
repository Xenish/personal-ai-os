# Architecture

## Purpose

This system is a personal, model-independent AI operating system.

The cloud core is the control plane. Workers are disposable execution nodes.

The architecture must support model changes, worker churn, and future capability growth without coupling core system behavior to any single model provider.

## Cloud Control Plane

The cloud control plane owns all persistent state, orchestration, authorization, and policy decisions.

Its responsibilities include:

- Worker registry and worker trust metadata
- Enrollment and worker token lifecycle
- Job creation, queueing, leasing, retries, and final state transitions
- Approval records and enforcement
- Artifact and log metadata
- Memory and future tool registry state

The control plane is the only authority for:

- Accepting or rejecting worker enrollment
- Deciding whether a worker may claim a job
- Deciding whether a tool invocation is allowed
- Issuing secrets or scoped credentials
- Recording authoritative job outcomes

Workers do not own durable state beyond temporary local execution data.

## Worker Execution Plane

Workers are temporary execution agents that connect outward to the cloud core over an authenticated channel.

Each worker is expected to:

- Pair with the system through an enrollment flow
- Announce its capabilities, trust level, and allowed job types
- Send heartbeat updates
- Pull eligible work from the control plane
- Execute jobs inside isolated workspaces
- Submit results, artifacts, and structured failure information

Workers are replaceable infrastructure. If a worker disappears, the system must preserve correctness and recover through retry or reassignment rather than rely on that node returning.

Worker-side isolated execution is intentionally abstracted behind a sandbox executor.
The first executor backend is Docker-based isolation level 1 for approved offline
workloads. See [docker-sandbox-executor-v1.md](./docker-sandbox-executor-v1.md).

The first general offline workload type is an immutable single-file Python script
job finalized through a draft-plus-enqueue flow. See
[python-script-job-runbook.md](./python-script-job-runbook.md).

## Pull-Based Communication

Communication is worker-initiated.

The cloud core never needs an inbound connection to a worker and should not assume worker network reachability.

The pull-based model is used because it:

- Keeps workers off the public internet
- Simplifies operation on consumer networks and mobile machines
- Reduces the attack surface of the execution plane
- Makes dynamic worker join and leave behavior easier to manage

The basic communication loop is:

1. Worker enrolls and receives approved credentials.
2. Worker sends heartbeat and capability metadata.
3. Worker requests leaseable work.
4. Cloud returns an eligible job or no-op response.
5. Worker executes inside its sandbox.
6. Worker submits result and the cloud commits final state.

## Job Lifecycle

The initial job lifecycle is designed around explicit queue and lease semantics.

Baseline states:

- `created`
- `queued`
- `assigned`
- `running`
- `completed`
- `failed`
- `interrupted`
- `retrying`
- `waiting_approval`
- `cancelled`

Expected lifecycle shape for the MVP:

1. A job is created and validated by the control plane.
2. The job enters the queue.
3. An eligible worker claims or leases the job through a concurrency-safe operation.
4. The lease creates a job attempt and marks the job as assigned or running.
5. The worker executes and periodically remains alive through heartbeat.
6. The worker submits success or failure.
7. The control plane validates the submission and records the terminal outcome.

If a worker disappears mid-execution, the control plane must treat the job as interrupted and decide whether to retry based on policy.

## Worker Lifecycle

Workers move through explicit lifecycle states rather than implicit availability assumptions.

Baseline worker states:

- `pending_approval`
- `online`
- `busy`
- `draining`
- `degraded`
- `offline`
- `disabled`
- `revoked`

Expected lifecycle:

1. A worker presents an enrollment request.
2. The cloud records the worker in `pending_approval`.
3. After approval, the worker can authenticate and become `online`.
4. While executing leased work, the worker may be treated as `busy`.
5. If heartbeat is late, the worker becomes `degraded`.
6. If heartbeat expiry passes, the worker becomes `offline`.
7. If the operator wants graceful shutdown, the worker enters `draining` and stops taking new jobs.
8. If trust is removed or credentials are compromised, the worker becomes `disabled` or `revoked`.

Worker availability must be derived from both worker state and active lease state, not from heartbeats alone.

## Trust Boundaries

The architecture has several hard trust boundaries.

### Boundary 1: User and operator approvals

Only the operator may approve sensitive actions such as enrollment, risky tool usage, secret access, destructive operations, or future deployment actions.

### Boundary 2: Cloud control plane

The control plane is trusted to enforce policy, permissions, schema validation, state transitions, and approval gates.

This trust must be constrained by auditability, explicit domain logic, and narrow service interfaces.

### Boundary 3: Worker runtime

Workers are trusted only to execute assigned work within their declared capability and token scope.

Workers are not trusted to invent new permissions, alter policy, or self-authorize sensitive actions.

### Boundary 4: Models

Models are untrusted decision-support components.

They may propose plans, code, tool intents, or critiques, but they do not execute tools, issue approvals, or mutate protected policy directly.

### Boundary 5: Generated code

Generated code is treated as potentially unsafe by default.

It must execute only in an isolated worker workspace and must never modify the cloud core kernel directly.

## Non-Goals for the Initial Slice

The first implementation slice does not include model adapters, chat UX, vector memory, self-improvement flows, or coding agents.

Those capabilities can be layered later only after the control plane and worker execution foundation are stable.
