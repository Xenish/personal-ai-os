#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

ENV_FILE="${PERSONAL_AI_ENV_FILE:-/etc/personal-ai/staging.env}"
PERSONAL_AI_PROJECT_NAME="${PERSONAL_AI_PROJECT_NAME:-personal-ai-staging}"
DOCKER_IMAGE_NAMESPACE="${DOCKER_IMAGE_NAMESPACE:-personal-ai-os}"
DEPLOY_LOCK_FILE="${DEPLOY_LOCK_FILE:-/var/lock/personal-ai-deploy.lock}"
BACKUP_LOCK_FILE="${BACKUP_LOCK_FILE:-/var/lock/personal-ai-backup.lock}"

log() {
  printf '[personal-ai] %s\n' "$*"
}

die() {
  printf '[personal-ai] ERROR: %s\n' "$*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"
}

load_env() {
  [ -f "${ENV_FILE}" ] || die "environment file not found: ${ENV_FILE}"
  set -a
  # shellcheck disable=SC1090
  . "${ENV_FILE}"
  set +a

  : "${PERSONAL_AI_ROOT:=/opt/personal-ai}"
  : "${PERSONAL_AI_REPOSITORY_DIR:=${PERSONAL_AI_ROOT}/repository}"
  : "${PERSONAL_AI_RELEASES_DIR:=${PERSONAL_AI_ROOT}/releases}"
  : "${PERSONAL_AI_CURRENT_LINK:=${PERSONAL_AI_ROOT}/current}"
  : "${HOST_ARTIFACTS_DIR:=/srv/personal-ai/artifacts}"
  : "${HOST_BACKUPS_DIR:=/srv/personal-ai/backups}"
  : "${HOST_RESTORE_REHEARSALS_DIR:=/srv/personal-ai/restore-rehearsals}"
  : "${BACKUP_RETENTION_DAYS:=7}"
  : "${MIN_ARTIFACT_FREE_SPACE_BYTES:=2147483648}"
  : "${MIN_BACKUP_FREE_SPACE_BYTES:=2147483648}"
  : "${CORE_API_LOOPBACK_HOST:=127.0.0.1}"
  : "${CORE_API_LOOPBACK_PORT:=8000}"
  : "${POSTGRES_READY_TIMEOUT_SECONDS:=60}"
  : "${POSTGRES_READY_POLL_INTERVAL_SECONDS:=2}"
}

compose() {
  PERSONAL_AI_ENV_FILE="${ENV_FILE}" \
    docker compose \
      --env-file "${ENV_FILE}" \
      --file "${SCRIPT_DIR}/compose.yml" \
      --project-name "${PERSONAL_AI_PROJECT_NAME}" \
      "$@"
}

ensure_directories() {
  mkdir -p \
    "${PERSONAL_AI_RELEASES_DIR}" \
    "${HOST_ARTIFACTS_DIR}" \
    "${HOST_BACKUPS_DIR}" \
    "${HOST_RESTORE_REHEARSALS_DIR}" \
    "$(dirname "${DEPLOY_LOCK_FILE}")" \
    "$(dirname "${BACKUP_LOCK_FILE}")"
}

acquire_lock() {
  local lock_file="$1"
  local fd="$2"
  eval "exec ${fd}>\"${lock_file}\""
  flock -n "${fd}" || die "another operation already holds ${lock_file}"
}

git_sha_for_ref() {
  local git_ref="${1:-HEAD}"
  git -C "${PERSONAL_AI_REPOSITORY_DIR}" rev-parse --verify "${git_ref}"
}

release_dir_for_sha() {
  local git_sha="$1"
  printf '%s/%s\n' "${PERSONAL_AI_RELEASES_DIR}" "${git_sha}"
}

core_api_image_for_sha() {
  local git_sha="$1"
  printf '%s/core-api:%s\n' "${DOCKER_IMAGE_NAMESPACE}" "${git_sha}"
}

maintenance_image_for_sha() {
  local git_sha="$1"
  printf '%s/maintenance-agent:%s\n' "${DOCKER_IMAGE_NAMESPACE}" "${git_sha}"
}

migration_image_for_sha() {
  local git_sha="$1"
  printf '%s/migration-job:%s\n' "${DOCKER_IMAGE_NAMESPACE}" "${git_sha}"
}

ensure_release_checkout() {
  local git_sha="$1"
  local release_dir
  release_dir="$(release_dir_for_sha "${git_sha}")"
  if [ -d "${release_dir}" ]; then
    return
  fi

  mkdir -p "${release_dir}"
  git -C "${PERSONAL_AI_REPOSITORY_DIR}" archive "${git_sha}" | tar -x -C "${release_dir}"
  printf '%s\n' "${git_sha}" > "${release_dir}/.release-sha"
}

build_release_images() {
  local git_sha="$1"
  local release_dir
  release_dir="$(release_dir_for_sha "${git_sha}")"

  docker build \
    -f "${release_dir}/deploy/docker/Dockerfile" \
    --target core-api \
    -t "$(core_api_image_for_sha "${git_sha}")" \
    "${release_dir}"
  docker build \
    -f "${release_dir}/deploy/docker/Dockerfile" \
    --target maintenance-agent \
    -t "$(maintenance_image_for_sha "${git_sha}")" \
    "${release_dir}"
  docker build \
    -f "${release_dir}/deploy/docker/Dockerfile" \
    --target migration-job \
    -t "$(migration_image_for_sha "${git_sha}")" \
    "${release_dir}"
}

current_release_sha() {
  if [ -L "${PERSONAL_AI_CURRENT_LINK}" ]; then
    basename "$(readlink "${PERSONAL_AI_CURRENT_LINK}")"
    return
  fi
  if [ -f "${PERSONAL_AI_ROOT}/current.sha" ]; then
    cat "${PERSONAL_AI_ROOT}/current.sha"
    return
  fi
  return 1
}

previous_release_sha() {
  local current_sha
  current_sha="$(current_release_sha 2>/dev/null || true)"
  find "${PERSONAL_AI_RELEASES_DIR}" -mindepth 1 -maxdepth 1 -type d -print \
    | xargs -n1 basename \
    | sort \
    | grep -vx "${current_sha}" \
    | tail -n 1
}

record_current_release() {
  local git_sha="$1"
  ln -sfn "$(release_dir_for_sha "${git_sha}")" "${PERSONAL_AI_CURRENT_LINK}"
  printf '%s\n' "${git_sha}" > "${PERSONAL_AI_ROOT}/current.sha"
}

http_status() {
  local url="$1"
  python3 - "$url" <<'PY'
import sys
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

url = sys.argv[1]
try:
    with urlopen(url, timeout=3) as response:
        print(response.status)
except HTTPError as exc:
    print(exc.code)
except (URLError, OSError):
    print("000")
PY
}

wait_for_http_status() {
  local url="$1"
  local expected_status="$2"
  local attempts="${3:-30}"
  local delay="${4:-2}"
  local status_code
  local i

  for ((i=1; i<=attempts; i+=1)); do
    status_code="$(http_status "${url}")"
    if [ "${status_code}" = "${expected_status}" ]; then
      return 0
    fi
    sleep "${delay}"
  done
  die "timed out waiting for ${url} to return ${expected_status}"
}

available_bytes() {
  local target="$1"
  df -Pk "${target}" | awk 'NR==2 {print $4 * 1024}'
}

require_free_space() {
  local target="$1"
  local minimum_bytes="$2"
  local label="$3"
  local available

  available="$(available_bytes "${target}")"
  if [ "${available}" -lt "${minimum_bytes}" ]; then
    die "${label} free space too low: ${available} bytes available, ${minimum_bytes} required"
  fi
}

latest_backup_dir() {
  find "${HOST_BACKUPS_DIR}" -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1
}

postgres_exec() {
  compose exec -T postgres sh -c "$1"
}

wait_for_postgres_ready() {
  local timeout_seconds="${1:-${POSTGRES_READY_TIMEOUT_SECONDS}}"
  local poll_interval_seconds="${2:-${POSTGRES_READY_POLL_INTERVAL_SECONDS}}"
  local elapsed_seconds=0

  while true; do
    if postgres_exec \
      'PGPASSWORD="$POSTGRES_PASSWORD" pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
      >/dev/null 2>&1; then
      return 0
    fi
    if [ "${elapsed_seconds}" -ge "${timeout_seconds}" ]; then
      die "timed out waiting for PostgreSQL readiness"
    fi
    sleep "${poll_interval_seconds}"
    elapsed_seconds=$((elapsed_seconds + poll_interval_seconds))
  done
}

alembic_version_table_exists() {
  local exists
  exists="$(
    postgres_exec \
      'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT to_regclass('\''public.alembic_version'\'') IS NOT NULL"'
  )"
  exists="$(printf '%s' "${exists}" | tr -d '[:space:]')"
  [ "${exists}" = "t" ]
}

current_db_revision() {
  postgres_exec 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT version_num FROM alembic_version LIMIT 1"'
}

current_db_revision_metadata() {
  local exists
  exists="$(
    postgres_exec \
      'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT to_regclass('\''public.alembic_version'\'') IS NOT NULL"'
  )"
  exists="$(printf '%s' "${exists}" | tr -d '[:space:]')"
  if [ "${exists}" = "t" ]; then
    current_db_revision | tr -d '[:space:]'
    return
  fi
  printf 'uninitialized\n'
}

target_head_revision() {
  local migration_image="$1"
  docker run --rm --entrypoint /bin/sh "${migration_image}" -c \
    "/app/.venv/bin/python -m alembic heads | awk 'NR==1 {print \$1}'"
}
