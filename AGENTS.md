# AGENTS.md

## Project purpose

This repository contains a personal, model-independent AI operating system.

The system is not a chatbot and must not be designed around a single model provider.

The cloud core is the control plane. Workers are temporary execution nodes.

## Architectural principles

Use a modular monolith for the cloud core.

Keep domain modules isolated through explicit service interfaces.

The cloud owns all persistent state and authorization decisions.

Workers use a pull-based job model.

Workers must never be reachable directly from the public internet.

Models may propose actions but may never execute tools directly.

Every tool execution must pass schema validation, permission checks and approval checks.

Generated modules must never modify the core kernel directly.

Generated code must run only inside an isolated worker workspace.

Security policies cannot be modified by generated modules or models.

Default to deny when permission behavior is unclear.

## Initial scope

The first vertical slice contains only:

- FastAPI health endpoint
- PostgreSQL connection
- Worker registry
- Worker enrollment placeholder
- Worker heartbeat
- PostgreSQL-backed job queue
- Job leasing
- Echo job execution
- Job result submission
- Unit and integration tests

Do not add:

- Model integrations
- Chat functionality
- Vector search
- Redis
- Kafka
- Celery
- Kubernetes
- Self-improvement functionality
- Coding agents
- Frontend applications

unless explicitly requested.

## Engineering rules

Use Python 3.12.

Use FastAPI, Pydantic v2, SQLAlchemy 2 and Alembic.

Use async database and HTTP operations.

Use UUIDs for externally exposed identifiers.

Store timestamps as timezone-aware UTC values.

Keep API schemas separate from database models.

Keep business logic out of FastAPI route handlers.

Route handlers may validate requests and call application services.

Do not access another module's tables directly through ad hoc queries.

Do not use global mutable state.

Do not silently catch exceptions.

Do not log secrets, access tokens, pairing codes or complete job payloads containing sensitive data.

Every state transition must be validated by domain logic.

Every external side effect must support idempotency where applicable.

## Database rules

Database schema changes must use Alembic migrations.

Do not use automatic schema creation in production startup.

Use explicit enum or constrained string values for states.

Separate jobs from job attempts.

Worker busy state should be derived from active leases when possible.

Queue claims must be concurrency-safe.

Use transactional operations for job claim and lease creation.

## Testing requirements

For every implementation task:

- Add or update unit tests.
- Add integration tests for database behavior where relevant.
- Test invalid state transitions.
- Test duplicate and idempotent requests.
- Test authorization or scope failures.
- Run the complete test suite.
- Run Ruff.
- Run mypy.

A task is not complete merely because the application starts.

## Security rules

Never commit secrets or real credentials.

Use `.env.example` only with placeholder values.

Do not execute arbitrary generated Python or shell code on the host.

Do not mount the Docker socket into job containers.

Do not grant a worker policy-management or approval permissions.

Do not introduce production deployment behavior without explicit approval.

Do not weaken tests or security checks merely to make a task pass.

## Working process

Before modifying code:

1. Inspect the relevant files.
2. State the intended change briefly.
3. Identify security and migration implications.
4. Implement the smallest coherent change.
5. Run focused tests.
6. Run the full quality suite.
7. Summarize changed files, test results and unresolved risks.

## Commands

Install dependencies:

```bash
uv sync
```

Run API:

```bash
uv run uvicorn apps.core_api.main:app --reload
```

Run worker:

```bash
uv run python -m apps.worker_agent.main
```

Run tests:

```bash
uv run pytest
```

Run lint:

```bash
uv run ruff check .
uv run ruff format --check .
```

Run type checking:

```bash
uv run mypy apps src
```

## Definition of done

A change is complete only when:

- Acceptance criteria are satisfied.
- Relevant tests exist and pass.
- Full tests pass.
- Ruff passes.
- Mypy passes.
- Database migrations are included when necessary.
- Public contracts are documented.
- No secrets are committed.
- Security behavior has not been weakened.
