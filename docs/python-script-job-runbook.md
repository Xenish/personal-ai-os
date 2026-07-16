# Python Script Job V1 Runbook

## Scope

V1 supports exactly one immutable Python script input artifact plus optional string
arguments.

Not supported:

- inline source code payloads
- multiple source files
- dependency installation
- `requirements.txt`
- network access
- arbitrary environment variables
- secrets inside the sandbox

## Execution Contract

- Python version: defined by the pinned sandbox image
- Execution profile: `python-safe-offline-v1`
- Network policy: deny-all
- Writable directory inside the container: `/job/output`
- Read-only script/input directory inside the container: `/job/input`
- Normalized script path inside the container: `/job/input/main.py`
- Timeout and resource defaults: controlled by `SANDBOX_*` settings
- Output limits: controlled by artifact service settings

The script never runs on the worker host. It runs only through `DockerSandboxExecutor`.
For local worker builds, `SANDBOX_IMAGE_REFERENCE` may be set to the actual local
image id produced by `scripts/build_python_sandbox_image.sh`.

## API Flow

### 1. Create draft job

```http
POST /api/v1/jobs
X-Admin-Token: <admin token>
Content-Type: application/json
```

```json
{
  "job_type": "python_script",
  "priority": 0,
  "max_attempts": 3
}
```

Response shape:

```json
{
  "job_id": "UUID",
  "job_type": "python_script",
  "state": "created"
}
```

### 2. Upload immutable script artifact

```http
POST /api/v1/jobs/{job_id}/artifacts/input
X-Admin-Token: <admin token>
Content-Type: multipart/form-data
```

Form fields:

- `logical_path=script.py`
- `upload=@script.py`

The client filename is metadata only. Inside the sandbox the worker normalizes the
script to `/job/input/main.py`.

### 3. Enqueue the finalized job

```http
POST /api/v1/jobs/{job_id}/enqueue
X-Admin-Token: <admin token>
Content-Type: application/json
```

```json
{
  "schema_version": 1,
  "script_artifact_id": "UUID",
  "arguments": []
}
```

The server validates the artifact binding, assigns `python-safe-offline-v1`, assigns
required capabilities, and transitions the job from `created` to `queued`.

### 4. Watch the job

```http
GET /api/v1/jobs/{job_id}
X-Admin-Token: <admin token>
```

The response includes:

- `state`
- canonical `payload`
- `execution_profile`
- bounded `result` when the job completes or fails terminally

### 5. Download output artifacts

```http
GET /api/v1/jobs/{job_id}/artifacts
X-Admin-Token: <admin token>
```

Then download a specific artifact:

```http
GET /api/v1/artifacts/{artifact_id}/download
X-Admin-Token: <admin token>
```

## Failure Classification

- `completed` with `exit_code = 0`: job completes successfully
- `non_zero_exit`: terminal failure for V1
- `timeout`: terminal failure for V1
- `resource_limit`: terminal failure for V1
- `docker_unavailable`: retryable infrastructure failure
- `image_unavailable`: retryable infrastructure failure
- `internal_error`: retryable infrastructure failure when it happens before workload start

Lease loss is not treated as script failure. The stale worker cancels the sandbox,
uploads no outputs, and publishes no terminal result.

## Isolation Notes

The Docker executor is isolation level 1.

It protects against common accidental host access and deny-listed execution modes,
but it is not a guarantee against all hostile code. The future migration path for
stronger isolation remains a microVM-backed executor.

## Pending Validation

The implementation is complete for local and automated verification, but the
following real-device operational scenarios are still pending and must not be
treated as complete:

- Real M5 and M1 enrollment over LAN
- M5 process crash while running `python_script` job
- Maintenance recovery
- M1 claim and completion
- M5 stale result rejection
- M1 offline/online recovery
