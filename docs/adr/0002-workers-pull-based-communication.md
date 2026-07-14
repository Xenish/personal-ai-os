# ADR 0002: Workers will use pull-based communication

## Status

Accepted

## Context

Workers may run on personal laptops, consumer networks, secondary machines, or future cloud nodes.

These machines should not require inbound exposure from the public internet.

## Decision

Workers will initiate communication to the cloud control plane and pull work when eligible.

The cloud core will not depend on opening direct inbound connections to workers for standard job dispatch.

## Consequences

Positive:

- Smaller attack surface for workers
- Easier operation behind NAT or changing local networks
- Simpler worker lifecycle management for intermittent machines
- Better fit for dynamic worker pools

Negative:

- Adds polling or long-poll coordination considerations
- Dispatch latency depends on the worker pull strategy

## Rationale

The pull model is the safest and most operationally practical default for a personal AI system that uses non-public worker machines as execution nodes.
