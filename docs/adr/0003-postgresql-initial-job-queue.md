# ADR 0003: PostgreSQL will be used as the initial job queue

## Status

Accepted

## Context

The initial scope requires a durable job queue, worker leasing, retries, and integration tests without introducing unnecessary infrastructure.

The system already expects PostgreSQL as the primary persistent store.

## Decision

PostgreSQL will be used as the initial job queue and lease coordination mechanism.

Jobs, attempts, leases, and worker-visible state will be modeled explicitly in relational tables with transactional claim logic.

## Consequences

Positive:

- Fewer moving parts in the MVP
- Strong transactional guarantees for claim and lease flows
- Easier testing and local setup
- Single source of truth for queue state and job history

Negative:

- Throughput characteristics are lower than a specialized queue at larger scale
- Care is required to avoid contention and inefficient polling

## Rationale

For the first vertical slice, correctness, auditability, and simplicity matter more than maximum queue throughput.

PostgreSQL is sufficient for the initial workload and aligns with the modular monolith approach.
