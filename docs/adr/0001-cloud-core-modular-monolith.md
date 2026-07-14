# ADR 0001: Cloud core will be a modular monolith

## Status

Accepted

## Context

The system needs a cloud control plane that owns persistent state, orchestration, authorization, approvals, and worker coordination.

At the current stage, the repository is building the first vertical slice, not a large distributed platform.

## Decision

The cloud core will be implemented as a modular monolith.

Domain areas will be kept isolated behind explicit service interfaces and separate schemas, but deployed initially as one application and one primary database boundary.

## Consequences

Positive:

- Faster iteration for the first vertical slice
- Simpler transactions across worker, job, and approval domains
- Lower operational overhead
- Easier local development and debugging

Negative:

- Requires discipline to avoid tight coupling between modules
- Future extraction of services may require refactoring if boundaries are ignored

## Rationale

The main risk at this stage is premature distribution, not insufficient scalability.

A modular monolith preserves architectural boundaries without incurring the complexity of a distributed control plane before the domain model is stable.
