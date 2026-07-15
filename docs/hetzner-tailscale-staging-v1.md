# Hetzner + Tailscale Single VPS Staging V1

## Reused foundation assets

This milestone reuses the existing Cloud Foundation V1 application images and runtime behavior:

- `deploy/docker/Dockerfile` image targets
- `deploy/docker/entrypoints/*.sh`
- API health endpoints and trusted proxy middleware
- `LocalFilesystemArtifactStore`
- maintenance advisory-lock behavior
- existing container smoke-test conventions

Incompatibilities found during inspection:

- `deploy/compose/staging.compose.yml` assumed a managed PostgreSQL service and published the API broadly instead of binding only to host loopback
- `deploy/compose/local-staging.simulation.compose.yml` is useful for local smoke tests but not for a provider-specific host topology
- the current global staging runbook did not define Tailscale host installation, loopback-only publish semantics, host backup layout, release locking, or rollback mechanics

## Target topology

```text
Hetzner VPS host
├── tailscaled on host
├── tailscale serve on host
├── Docker Engine + Compose plugin
├── postgres container
├── migration one-shot container
├── core-api container
├── maintenance-agent container
├── /srv/personal-ai/artifacts
└── /srv/personal-ai/backups
```

Properties:

- only `127.0.0.1:8000` is host-published
- Tailscale Serve terminates tailnet HTTPS and proxies to `127.0.0.1:8000`
- PostgreSQL has no public or host-published port
- workers remain outbound-only and pull over HTTPS
- the VPS never initiates worker connections

## Host filesystem layout

Use the following server-owned paths:

```text
/opt/personal-ai/
├── repository/
├── releases/
└── current -> /opt/personal-ai/releases/<git-sha>

/srv/personal-ai/
├── artifacts/
├── backups/
└── restore-rehearsals/

/etc/personal-ai/
└── staging.env
```

Rules:

- `/etc/personal-ai/staging.env` stays outside Git
- set owner to `root:personalai` or stricter and mode `0640` or stricter
- never store worker credentials in the repository checkout
- do not use the repository itself as writable runtime storage
- do not return absolute host paths in API payloads or logs

## Server user

Prepare a dedicated deployment user such as `personalai`.

Recommended posture:

- SSH key authentication only
- `PasswordAuthentication no`
- limited sudo where practical
- `docker` group access only when understood as privileged-equivalent
- routine application runtime stays inside existing non-root containers
- do not depend on root SSH for normal deployments

## Hetzner project and server creation

1. Create a Hetzner Cloud project manually.
2. Upload your SSH public key.
3. Create one CX23-class server.
4. Choose Ubuntu 24.04 LTS or the current supported Ubuntu LTS image.
5. Enable Hetzner server backups in the Hetzner Console.

Notes from current Hetzner docs:

- backups are billed at 20% of the server price and provide seven backup slots
- server backups cover the server disk, not attached volumes

Sources:

- [Hetzner backup overview](https://docs.hetzner.com/cloud/servers/backups-snapshots/overview/)
- [Hetzner billing FAQ](https://docs.hetzner.com/cloud/billing/faq/)

## Hetzner firewall phases

### Initial provisioning

Allow only:

- TCP `22` from your current public IP
- outbound traffic for package updates, Tailscale control connectivity, Docker image pulls, and future external APIs

Do not expose:

- PostgreSQL
- Core API
- Docker daemon
- artifact storage
- Maintenance Agent

### After Tailscale verification

Preferred final state:

- no public application ports
- remove public SSH, or keep a narrowly restricted break-glass rule only
- use Tailscale or Tailscale SSH for routine administration

Do not create any `0.0.0.0/0` rule for API port `8000`.

## Bootstrap

Copy the repository to the server first, then run:

```bash
sudo /opt/personal-ai/repository/deploy/hetzner/bootstrap.sh
```

What the bootstrap does:

- installs Docker Engine and the Compose plugin from Ubuntu packages
- installs Git, curl, jq, logrotate, unattended-upgrades, and basic utilities
- creates the `personalai` user if missing
- prepares `/opt/personal-ai`, `/srv/personal-ai`, and `/etc/personal-ai`
- installs the Tailscale apt repository and package
- enables unattended security updates
- installs the backup systemd unit and timer files

What the bootstrap does not do:

- it does not authenticate Tailscale
- it does not embed any auth key, repository credential, or app secret
- it does not disable SSH before you verify Tailscale access
- it does not create a live Hetzner server

## Tailscale host installation and authentication

Install Tailscale on the host, not in Docker.

Authenticate explicitly and manually after bootstrap. Example flow:

```bash
sudo tailscale up --ssh --advertise-tags=tag:personal-ai-core
```

For non-interactive provisioning, use a narrowly scoped one-time auth key, but do not place it in:

- Git
- cloud-init
- Compose files
- `/etc/personal-ai/staging.env`

Operational guidance from current Tailscale docs:

- Serve requires HTTPS enabled in the tailnet
- `tailscale serve` shares a local service only within the tailnet
- current CLI syntax is `tailscale serve [flags] <target>`

Sources:

- [Tailscale Serve overview](https://tailscale.com/docs/features/tailscale-serve)
- [Tailscale CLI serve reference](https://tailscale.com/docs/reference/tailscale-cli/serve)

Before closing public SSH:

1. verify the VPS appears in the tailnet
2. verify MagicDNS
3. verify Tailscale SSH or plain SSH over Tailscale from the M5
4. verify HTTPS access to the Core API through the MagicDNS hostname

## Suggested Tailscale ACL shape

Grant only what V1 needs:

- operator devices may access the Core API HTTPS service
- approved worker devices may access the Core API HTTPS service
- unrelated devices get no implicit access
- the VPS does not receive broad access to worker-local services

Do not configure:

- Tailscale Funnel
- exit node behavior
- subnet routing

## Tailscale Serve

Configure Serve only after `tailscale up` succeeds.

Helper:

```bash
sudo PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env \
  /opt/personal-ai/current/deploy/hetzner/tailscale-serve.sh configure
```

This configures:

- `tailscale serve http://127.0.0.1:8000`

Then verify:

```bash
tailscale serve status --json
curl -fsS https://<magicdns-hostname>/health/live
curl -fsS https://<magicdns-hostname>/health/ready
```

Do not enable Funnel.

## Environment file

Create `/etc/personal-ai/staging.env` manually from [`deploy/hetzner/env.example`](/Users/ilkercem/personal-ai-os/deploy/hetzner/env.example).

Minimum required values:

- `APP_ENV=staging`
- `POSTGRES_PASSWORD`
- `DATABASE_URL=postgresql+asyncpg://...@postgres:5432/personal_ai_os`
- `ALEMBIC_DATABASE_URL=postgresql+asyncpg://...@postgres:5432/personal_ai_os`
- `ADMIN_API_TOKEN`
- `CORE_API_BASE_URL=https://<magicdns-hostname>`
- `ALLOWED_HOSTS=<magicdns-hostname>`
- `TRUSTED_PROXY_COUNT=1`
- `ARTIFACT_STORAGE_ROOT=/var/lib/personal-ai-os/artifacts`

Notes:

- placeholder secrets are rejected by existing staging validation
- leave `CORS_ALLOWED_ORIGINS` empty until Operator Web exists
- `TRUSTED_PROXY_COUNT=1` assumes Tailscale Serve is the single trusted reverse proxy hop
- the application still binds `0.0.0.0` inside the container, but Docker publishes only to host loopback

Suggested permission hardening:

```bash
sudo chown root:personalai /etc/personal-ai/staging.env
sudo chmod 0640 /etc/personal-ai/staging.env
```

## Compose topology

Provider-specific Compose file: [`deploy/hetzner/compose.yml`](/Users/ilkercem/personal-ai-os/deploy/hetzner/compose.yml)

Services:

- `postgres`
  - `postgres:16.9-alpine`
  - named volume persistence
  - no published port
  - health check enabled
- `migration`
  - one-shot profile
  - same revision image family as API and maintenance
  - `restart: "no"`
- `core-api`
  - binds only to `127.0.0.1:8000`
  - bind-mounts persistent artifact storage
  - readiness health check
  - read-only root filesystem
- `maintenance-agent`
  - separate container
  - no published port
  - no artifact mount
  - advisory-lock behavior unchanged

All app containers:

- drop all Linux capabilities
- set `no-new-privileges`
- avoid host networking
- avoid privileged mode
- avoid Docker socket mounts
- use bounded Docker log rotation

## First deployment

Warning: deployment runs a real migration and updates live staging containers.

1. SSH into the server.
2. Clone the repository to `/opt/personal-ai/repository`.
3. Copy `deploy/hetzner/env.example` to `/etc/personal-ai/staging.env` and fill real secrets.
4. Deploy a selected commit:

```bash
sudo -u personalai PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env \
  /opt/personal-ai/repository/deploy/hetzner/deploy.sh <git-ref-or-sha>
```

Deployment flow:

1. resolve the exact Git SHA
2. create or reuse `/opt/personal-ai/releases/<sha>`
3. build `core-api`, `maintenance-agent`, and `migration-job` images tagged with that SHA
4. take a pre-deploy application backup
5. run the migration one-shot container
6. update `core-api` and `maintenance-agent`
7. verify `/health/live` and `/health/ready`
8. update `/opt/personal-ai/current`

Safety properties:

- no floating `latest` tag is the deployment authority
- deployment uses a host-local `flock`
- a second concurrent deployment exits clearly
- migrations do not run inside API startup

## Status and diagnostics

Use:

```bash
sudo PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env \
  /opt/personal-ai/current/deploy/hetzner/status.sh
```

It reports:

- deployed Git SHA
- container states
- API liveness and readiness status codes
- PostgreSQL health
- artifact and backup free space
- last backup directory
- Tailscale state
- Tailscale Serve status

It does not print secrets from the environment file.

## Rollback

Warning: rollback changes the running application revision. It does not downgrade PostgreSQL automatically.

Use:

```bash
sudo -u personalai PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env \
  /opt/personal-ai/repository/deploy/hetzner/rollback.sh [target-sha]
```

Behavior:

- defaults to the previous retained release if no SHA is given
- refuses rollback when the current database Alembic revision does not match the target app head
- does not run `alembic downgrade`
- restarts only the application containers
- verifies readiness before updating the current release pointer

If schema compatibility is uncertain, restore from backup instead of forcing an app-only rollback.

## Backups

Warning: backup reads live staging state and writes compressed archives under `/srv/personal-ai/backups`.

Run manually:

```bash
sudo PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env \
  /opt/personal-ai/current/deploy/hetzner/backup.sh
```

Backup contents:

- PostgreSQL logical dump
- current Alembic revision
- artifact metadata summary
- artifact file manifest with SHA-256 and size
- compressed artifact archive
- top-level checksum manifest

Properties:

- uses a temporary directory and atomic rename
- returns non-zero on failure
- applies retention by age
- does not log credentials

Complementary backup layers:

- Hetzner server backups protect the VM disk
- application backups protect PostgreSQL logical state and artifact bytes in a controlled format

These are complementary, not an atomic multi-store snapshot.

## Backup scheduling

Install and enable after the first successful deployment:

```bash
sudo systemctl enable --now personal-ai-backup.timer
sudo systemctl status personal-ai-backup.timer
```

Schedule:

- daily
- randomized delay up to 15 minutes
- persistent catch-up after downtime

The timer does not store credentials in the unit file. The service reads `/etc/personal-ai/staging.env`.

## Restore rehearsal

Warning: restore rehearsal creates a temporary database and a temporary API container. It does not overwrite live staging data.

Run:

```bash
sudo PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env \
  /opt/personal-ai/current/deploy/hetzner/restore-rehearsal.sh [/srv/personal-ai/backups/<timestamp>]
```

Behavior:

- restores the PostgreSQL dump into a temporary database
- restores artifacts into `/srv/personal-ai/restore-rehearsals/<timestamp>`
- verifies backup checksums
- verifies artifact file presence, size, and SHA-256
- starts a temporary API instance against restored resources
- writes `restore-rehearsal.ok` into the backup directory on success

## Smoke-test sequence

Use this checklist after first deployment and after meaningful platform changes:

1. verify SSH over Tailscale
2. verify Tailscale Serve HTTPS
3. verify `/health/live`
4. verify `/health/ready`
5. verify current Alembic head
6. verify Operator summary API with `X-Admin-Token`
7. create a pairing code
8. pair the M5 worker
9. verify worker heartbeat
10. run an `echo` job
11. run a `python_script` job
12. download one output artifact and verify SHA-256
13. restart the Maintenance Agent and confirm recovery
14. restart the API container and confirm artifact persistence
15. restart PostgreSQL and confirm job persistence
16. run an application backup
17. run a restore rehearsal

The physical M1 failover rehearsal remains deferred in this milestone.

## Static validation and quality commands

Deployment static validation:

```bash
./scripts/validate_hetzner_assets.sh
docker compose --env-file deploy/hetzner/env.example -f deploy/hetzner/compose.yml config --format json --no-env-resolution
```

Full repository checks:

```bash
uv run alembic upgrade head
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy apps src
./scripts/smoke_test_containers.sh
```

## Routine updates

- Ubuntu security updates: handled via unattended-upgrades
- Docker Engine updates: perform manually during a maintenance window, then rerun smoke tests
- Tailscale updates: update the host package manually and re-check `tailscale serve status`
- PostgreSQL major upgrades: not automatic, require explicit planning, backup, and rehearsal
- application updates: deploy by Git SHA with `deploy.sh`

## Troubleshooting

- readiness fails with `database=error`: inspect `docker compose ps`, PostgreSQL logs, and `/etc/personal-ai/staging.env`
- readiness fails with `artifact_storage=error`: verify `/srv/personal-ai/artifacts` ownership and bind mount
- Tailscale HTTPS hostname unreachable: verify `tailscale status`, HTTPS enabled in the tailnet, and `tailscale serve status`
- deployment blocked by lock: confirm no active deploy or backup process before removing a stale lock
- rollback refused: database schema is ahead of the target release; restore from backup or deploy a compatible forward fix

## Cost shutdown and deletion

Warning: deleting the server destroys live staging state unless you restored or copied the backups elsewhere.

Suggested sequence:

1. run a fresh application backup
2. verify `restore-rehearsal.ok` exists for the latest backup
3. copy `/srv/personal-ai/backups` off-host if you need longer retention
4. disable the timer
5. delete the Hetzner server from the console
6. revoke or delete the Tailscale node

## Deferred items

Explicitly out of scope for this milestone:

- Hetzner API automation
- Terraform or Ansible
- public reverse proxy
- public domain
- Tailscale Funnel
- Operator Web
- Tool Registry
- Permission Engine
- Approval Center
- model providers
- chat
- Redis, Celery, Kafka, Kubernetes
- physical M1 failover rehearsal
