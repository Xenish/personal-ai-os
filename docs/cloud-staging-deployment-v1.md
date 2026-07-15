# Cloud Staging Deployment V1

## Scope

This runbook prepares a single-instance staging deployment for the Personal AI OS
core. It does not create live provider infrastructure.

Topology:

```text
trusted remote client
        |
      HTTPS
        |
  Core API container
        |
Managed PostgreSQL
        |
Persistent artifact volume

Maintenance agent container
        |
Managed PostgreSQL

One-shot migration job
        |
Managed PostgreSQL
```

Workers remain outbound-only and pull jobs over HTTPS.

## Required secrets and environment

Required before deployment:

- `APP_ENV=staging`
- `DATABASE_URL`
- `ALEMBIC_DATABASE_URL`
- `ADMIN_API_TOKEN`
- `CORE_API_BASE_URL`
- `ALLOWED_HOSTS`
- `CORS_ALLOWED_ORIGINS`
- `TRUSTED_PROXY_COUNT`
- `ARTIFACT_STORAGE_ROOT=/var/lib/personal-ai-os/artifacts`
- `DB_POOL_SIZE`
- `DB_MAX_OVERFLOW`
- `DB_POOL_TIMEOUT_SECONDS`

Rules:

- `CORE_API_BASE_URL` must use `https://`.
- `ALLOWED_HOSTS` must list the public hostnames explicitly.
- `CORS_ALLOWED_ORIGINS` may be empty until Operator Web exists.
- Do not reuse placeholder secrets from `.env.example`.
- PostgreSQL TLS verification must remain enabled in provider configuration.

## Build and release order

Release order is fixed:

1. Build immutable images from the same git revision.
2. Run the one-shot migration job.
3. Verify migrations completed successfully.
4. Deploy or update the Core API container.
5. Deploy or update the Maintenance Agent container.
6. Run staging smoke tests.

Do not auto-run migrations during API startup.
Do not use `alembic stamp head` as a deployment shortcut.

## Image build

Build targets from the repo root:

```bash
docker build -f deploy/docker/Dockerfile --target core-api -t personal-ai-os/core-api:staging .
docker build -f deploy/docker/Dockerfile --target maintenance-agent -t personal-ai-os/maintenance-agent:staging .
docker build -f deploy/docker/Dockerfile --target migration-job -t personal-ai-os/migration-job:staging .
```

Properties:

- Python 3.12
- deterministic dependency installation via `uv.lock`
- non-root runtime user `10001:10001`
- read-only root filesystem support
- writable artifact mount only at `ARTIFACT_STORAGE_ROOT`

## Migration execution

Run the migration image before updating the API:

```bash
docker compose -f deploy/compose/staging.compose.yml --profile migration run --rm migration
```

If migrations fail:

- stop the release
- do not deploy the new API image
- inspect the migration logs
- restore from backup before any manual downgrade decision

## API deployment

Deploy one API instance first.

Reason:

- the current artifact implementation uses `LocalFilesystemArtifactStore`
- the current staging scope assumes one shared persistent volume
- the current runtime has not been validated for multi-instance horizontal scaling

Attach:

- the managed PostgreSQL connection string
- the persistent artifact volume at `/var/lib/personal-ai-os/artifacts`
- a trusted HTTPS-terminating proxy in front of the API

Expected health endpoints:

- `GET /health` and `GET /health/live`: liveness
- `GET /health/ready`: readiness

## Maintenance agent deployment

Run the maintenance agent as a separate container from the same application
revision.

Behavior:

- it reuses the PostgreSQL advisory lock
- only one active maintainer should perform work
- not acquiring the lock is not a crash condition
- `SIGTERM` stops future cycles and lets the current bounded cycle finish

Do not run maintenance logic inside API startup.

## Persistent artifact volume contract

V1 artifact storage is local filesystem based.

Requirements:

- mount a dedicated persistent volume
- keep source code and artifact bytes on separate filesystems
- do not serve the artifact directory directly
- route all downloads through the API

Current scaling limit:

```text
LocalFilesystemArtifactStore + one API instance + one shared persistent volume
```

Future migration path:

- move artifact bytes to object storage
- keep artifact metadata in PostgreSQL
- revisit multi-instance API support after object storage cutover

## Health verification

After deployment:

1. verify `GET /health/live` returns `200`
2. verify `GET /health/ready` returns `200`
3. verify the Maintenance Agent is running
4. inspect logs for startup validation failures

Readiness must fail safely if PostgreSQL or artifact storage is unavailable.

## Initial admin token handling

- inject `ADMIN_API_TOKEN` through the deployment platform secret manager
- do not log it
- do not store it in Compose files or git
- rotate it if exposed during operator testing

## Worker update and pairing

After the cloud core is healthy:

1. update worker configuration so `CORE_API_BASE_URL` points to the staging HTTPS URL
2. create a worker pairing through Operator Control API V1
3. approve the pairing
4. confirm the worker receives its credential over HTTPS

## Smoke tests

Run these after deploy:

1. pair the M5 worker to the staging core
2. submit and complete an `echo` job
3. submit and complete a `python_script` job
4. upload and download one artifact through the API
5. stop and restart the Maintenance Agent, then verify recovery remains healthy

The physical M5/M1 failover rehearsal remains pending and is not complete in V1.

## Rollback

### Application rollback

- deploy the previous immutable API and maintenance images
- use this only when the schema remains backward compatible

### Database rollback

- not an automatic deployment response
- requires explicit review
- requires a current backup
- Alembic downgrade is not the default recovery path

If a migration is not backward compatible, application rollback alone may be
unsafe.

## Backup verification

Before risky future migrations:

1. verify PostgreSQL backups are recent and restorable
2. verify artifact volume backups are recent and restorable
3. restore into new resources before replacing existing staging data
