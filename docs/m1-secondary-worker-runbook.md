# M1 Secondary Worker Runbook

This runbook validates a real second worker on an M1 Mac over the local network.

## 1. Start the control plane on the primary Mac

Use a LAN-reachable bind address:

```bash
cd /Users/ilkercem/personal-ai-os
cp .env.example .env
uv sync
docker compose up -d
uv run alembic upgrade head
API_HOST=0.0.0.0 uv run uvicorn apps.core_api.main:app --host 0.0.0.0 --port 8000
```

Start the maintenance agent in a second terminal:

```bash
cd /Users/ilkercem/personal-ai-os
uv run python -m apps.maintenance_agent.main
```

Find the primary Mac LAN IP:

```bash
ipconfig getifaddr en0
```

Example result:

```text
192.168.1.24
```

## 2. Verify network connectivity from the M1 Mac

On the M1 Mac:

```bash
curl http://192.168.1.24:8000/health
```

Expected result:

```json
{"status":"ok"}
```

## 3. Enroll the M1 worker

On the M1 Mac:

```bash
curl -s http://192.168.1.24:8000/api/v1/workers/enroll \
  -H 'Content-Type: application/json' \
  -d '{
    "display_name": "m1-secondary",
    "public_key": null,
    "capabilities": ["python", "arm64"],
    "allowed_job_types": ["echo"],
    "max_concurrent_jobs": 1
  }'
```

Save the returned `worker_id`.

## 4. Approve the M1 worker

On the primary Mac:

```bash
WORKER_ID=<worker-id-from-enroll>

curl -s -X POST "http://localhost:8000/api/v1/workers/$WORKER_ID/approve" \
  -H 'X-Admin-Token: dev-admin-token' \
  -H 'Content-Type: application/json' \
  -d '{
    "trust_level": "standard",
    "allowed_job_types": ["echo"],
    "max_concurrent_jobs": 1
  }'
```

Save the returned `credential_token`.

## 5. Start the M1 worker process

On the M1 Mac:

```bash
cd /Users/ilkercem/personal-ai-os
uv sync
export CORE_API_BASE_URL=http://192.168.1.24:8000
export WORKER_ID=<worker-id-from-enroll>
export WORKER_BEARER_TOKEN=<credential-token-from-approve>

uv run python -m apps.worker_agent.main
```

## 6. Verify capability reporting and heartbeat

On the primary Mac:

```bash
curl -s "http://localhost:8000/api/v1/workers/$WORKER_ID" \
  -H 'X-Admin-Token: dev-admin-token'
```

Validate:

- `state` becomes `online`
- `capabilities` contains `python` and `arm64`
- `allowed_job_types` contains `echo`
- `last_heartbeat_at` is populated

## 7. Validate worker draining

Request draining on the M1 worker:

```bash
curl -s -X POST "http://localhost:8000/api/v1/workers/$WORKER_ID/drain" \
  -H 'X-Admin-Token: dev-admin-token'
```

Validate:

- worker state becomes `draining`
- no new jobs are claimed by the M1 worker
- existing in-flight work may continue

To return to normal claim behavior for a fresh rehearsal, restart with a newly enrolled worker or use a separate worker that is not draining.

## 8. Validate offline recovery

On the M1 Mac, stop the worker process:

```bash
pkill -f "apps.worker_agent.main"
```

Wait for maintenance thresholds to pass. Defaults:

- `WORKER_DEGRADED_AFTER_SECONDS=45`
- `WORKER_OFFLINE_AFTER_SECONDS=90`

On the primary Mac:

```bash
curl -s "http://localhost:8000/api/v1/workers/$WORKER_ID" \
  -H 'X-Admin-Token: dev-admin-token'
```

Validate:

- worker first becomes `degraded`
- then becomes `offline`

Restart the worker on the M1 Mac with the same credential:

```bash
export CORE_API_BASE_URL=http://192.168.1.24:8000
export WORKER_ID=<worker-id-from-enroll>
export WORKER_BEARER_TOKEN=<credential-token-from-approve>
uv run python -m apps.worker_agent.main
```

Validate from the primary Mac that a fresh heartbeat returns the worker to `online`.

## 9. Validate real failover

Use two workers:

- the original local worker on the primary Mac
- the M1 secondary worker

Create a job:

```bash
curl -s http://localhost:8000/api/v1/jobs \
  -H 'X-Admin-Token: dev-admin-token' \
  -H 'Content-Type: application/json' \
  -d '{
    "job_type": "echo",
    "priority": 10,
    "payload": {"message": "real-device-failover"},
    "required_capabilities": ["python"],
    "required_trust_level": "standard",
    "max_attempts": 2
  }'
```

Then:

1. Let Worker A claim the job.
2. Kill Worker A before completion.
3. Wait for lease expiry and maintenance recovery.
4. Confirm Worker B claims the requeued job.
5. Confirm Worker B completes it.
6. Confirm any stale completion from Worker A is rejected.

Expected final state:

- job is `completed`
- attempt 1 is `expired`
- attempt 2 is `completed`
- failed worker ages to `degraded` then `offline`
