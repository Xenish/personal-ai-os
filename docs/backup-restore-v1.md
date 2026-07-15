# Backup And Restore V1

## Scope

Cloud Foundation V1 stores durable data in two places:

- PostgreSQL for metadata and control-plane state
- a persistent artifact volume for artifact bytes

These stores are not atomically snapshotted together in V1.

## PostgreSQL backup

Recommended baseline:

- provider-managed snapshots or scheduled logical backups
- daily retention at minimum
- longer retention according to provider policy

Rules:

- verify backups regularly
- restore into a new database before replacing an existing database
- treat point-in-time recovery as a provider-managed future capability, not a V1 guarantee

Example logical backup:

```bash
pg_dump --format=custom --no-owner --file personal-ai-os-staging.dump "$DATABASE_URL"
```

## Artifact volume backup

Recommended baseline:

- provider volume snapshots or filesystem-level backup
- checksum generation during backup
- explicit retention policy

Rules:

- restore into a new directory or volume
- verify filesystem ownership and permissions after restore
- do not restore directly over an active runtime mount

Example checksum manifest:

```bash
find /var/lib/personal-ai-os/artifacts -type f -print0 | sort -z | xargs -0 sha256sum > artifacts.sha256
```

## Consistency limitation

Because PostgreSQL metadata and artifact bytes are backed up independently, V1 may
produce:

- metadata that references a missing artifact file
- orphan artifact files with no metadata row

V1 does not claim atomic cross-store snapshots unless the selected provider offers
that guarantee externally.

## Safest practical backup order

For the safest V1 backup window:

1. pause new risky operator actions if possible
2. allow current artifact writes to settle
3. capture the PostgreSQL backup
4. capture the artifact-volume backup immediately after
5. record timestamps for both backups

For high-risk changes, prefer a short maintenance window over fully live backups.

## Restore rehearsal

Staging restore order:

1. create a new PostgreSQL database
2. restore the PostgreSQL backup into that database
3. create a new artifact volume or directory
4. restore the artifact backup into that volume
5. verify ownership and permissions
6. run integrity checks
7. start the API against the restored resources
8. run smoke tests before switching traffic

## Integrity checks

Use one or more of:

- metadata row counts by table
- artifact file existence checks against `job_artifacts.storage_key`
- file size comparisons
- SHA-256 verification on a bounded sample or the complete set, depending on size

Suggested SQL spot checks:

```sql
SELECT COUNT(*) FROM jobs;
SELECT COUNT(*) FROM job_attempts;
SELECT COUNT(*) FROM job_artifacts;
SELECT COUNT(*) FROM workers;
```

Suggested artifact existence sampling:

```bash
python - <<'PY'
from pathlib import Path
import random

root = Path("/var/lib/personal-ai-os/artifacts")
files = [path for path in root.rglob("*") if path.is_file()]
sample = files if len(files) <= 100 else random.sample(files, 100)
for path in sample:
    print(path)
PY
```

## Non-destructive local rehearsal

Use restored copies only:

- restore PostgreSQL into a disposable database
- restore artifacts into a disposable directory
- point a disposable API instance at those restored resources

Do not run automated restore tests against real production data.
