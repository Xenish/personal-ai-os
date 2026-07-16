#!/usr/bin/env bash
set -euo pipefail

SCRIPT_PATH="${1:?usage: staging_smoke.sh /absolute/path/to/script.py}"
SMOKE_ENV_FILE="${PERSONAL_AI_SMOKE_ENV_FILE:-}"

if [ -n "${SMOKE_ENV_FILE}" ]; then
  set -a
  # shellcheck disable=SC1090
  . "${SMOKE_ENV_FILE}"
  set +a
fi

: "${STAGING_CORE_URL:?STAGING_CORE_URL is required}"
: "${STAGING_ADMIN_API_TOKEN:?STAGING_ADMIN_API_TOKEN is required}"
: "${STAGING_WORKER_ID:?STAGING_WORKER_ID is required}"

command -v curl >/dev/null 2>&1 || { printf 'missing required command: curl\n' >&2; exit 1; }
command -v jq >/dev/null 2>&1 || { printf 'missing required command: jq\n' >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { printf 'missing required command: python3\n' >&2; exit 1; }
command -v shasum >/dev/null 2>&1 || { printf 'missing required command: shasum\n' >&2; exit 1; }

tmp_dir="$(mktemp -d)"
cleanup() {
  rm -rf "${tmp_dir}"
}
trap cleanup EXIT

api() {
  local method="$1"
  local path="$2"
  shift 2
  curl -fsS -X "${method}" \
    -H "X-Admin-Token: ${STAGING_ADMIN_API_TOKEN}" \
    "$@" \
    "${STAGING_CORE_URL}${path}"
}

poll_job_terminal() {
  local job_id="$1"
  local state=""
  local attempt
  for attempt in $(seq 1 60); do
    state="$(api GET "/api/v1/jobs/${job_id}" | jq -r '.state')"
    case "${state}" in
      completed|failed|cancelled|interrupted)
        printf '%s\n' "${state}"
        return 0
        ;;
    esac
    sleep 2
  done
  printf 'timed out waiting for job %s\n' "${job_id}" >&2
  return 1
}

script_sha="$(shasum -a 256 "${SCRIPT_PATH}" | awk '{print $1}')"

curl -fsS "${STAGING_CORE_URL}/health" >/dev/null
curl -fsS "${STAGING_CORE_URL}/health/ready" >/dev/null

worker_state="$(
  api GET "/api/v1/operator/workers/${STAGING_WORKER_ID}" | jq -r '.state'
)"
[ "${worker_state}" = "online" ] || {
  printf 'worker %s is not online: %s\n' "${STAGING_WORKER_ID}" "${worker_state}" >&2
  exit 1
}

echo_job_id="$(
  api POST /api/v1/jobs \
    -H 'Content-Type: application/json' \
    --data '{"job_type":"echo","priority":0,"payload":{"message":"staging-smoke"},"required_capabilities":[],"required_trust_level":"standard","max_attempts":1}' \
    | jq -r '.job_id'
)"
echo_state="$(poll_job_terminal "${echo_job_id}")"
[ "${echo_state}" = "completed" ] || {
  printf 'echo job failed with state %s\n' "${echo_state}" >&2
  exit 1
}

python_job_id="$(
  api POST /api/v1/jobs \
    -H 'Content-Type: application/json' \
    --data '{"job_type":"python_script","priority":0,"max_attempts":1,"payload":{},"required_capabilities":[],"required_trust_level":"standard"}' \
    | jq -r '.job_id'
)"

input_upload_json="$(
  api POST "/api/v1/jobs/${python_job_id}/artifacts/input" \
    -F "logical_path=script.py" \
    -F "upload=@${SCRIPT_PATH};type=text/x-python"
)"
input_artifact_id="$(printf '%s' "${input_upload_json}" | jq -r '.artifact_id')"
input_sha="$(printf '%s' "${input_upload_json}" | jq -r '.sha256')"
[ "${input_sha}" = "${script_sha}" ] || {
  printf 'uploaded input sha mismatch\n' >&2
  exit 1
}

api POST "/api/v1/jobs/${python_job_id}/enqueue" \
  -H 'Content-Type: application/json' \
  --data "{\"schema_version\":1,\"script_artifact_id\":\"${input_artifact_id}\",\"arguments\":[]}" \
  >/dev/null

python_state="$(poll_job_terminal "${python_job_id}")"
[ "${python_state}" = "completed" ] || {
  printf 'python_script job failed with state %s\n' "${python_state}" >&2
  exit 1
}

artifact_json="$(
  api GET "/api/v1/operator/jobs/${python_job_id}/artifacts" \
    | jq -c '[.[] | select(.role == "output")] | first'
)"
[ "${artifact_json}" != "null" ] || {
  printf 'python_script job produced no output artifact\n' >&2
  exit 1
}
artifact_id="$(printf '%s' "${artifact_json}" | jq -r '.artifact_id')"
artifact_sha="$(printf '%s' "${artifact_json}" | jq -r '.sha256')"
download_path="${tmp_dir}/artifact.bin"

api GET "/api/v1/operator/artifacts/${artifact_id}/download" -o "${download_path}" >/dev/null

downloaded_sha="$(shasum -a 256 "${download_path}" | awk '{print $1}')"
[ "${downloaded_sha}" = "${artifact_sha}" ] || {
  printf 'downloaded output sha mismatch\n' >&2
  exit 1
}

printf 'health=ok\n'
printf 'worker_state=%s\n' "${worker_state}"
printf 'echo_job_id=%s\n' "${echo_job_id}"
printf 'python_job_id=%s\n' "${python_job_id}"
printf 'input_sha256=%s\n' "${input_sha}"
printf 'output_artifact_id=%s\n' "${artifact_id}"
printf 'output_sha256=%s\n' "${downloaded_sha}"
