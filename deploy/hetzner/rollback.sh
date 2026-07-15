#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/hetzner/_common.sh
. "${SCRIPT_DIR}/_common.sh"

main() {
  require_command docker
  require_command flock
  load_env
  ensure_directories
  acquire_lock "${DEPLOY_LOCK_FILE}" 9

  local target_sha="${1:-}"
  if [ -z "${target_sha}" ]; then
    target_sha="$(previous_release_sha)"
  fi
  [ -n "${target_sha}" ] || die "no previous release available for rollback"
  ensure_release_checkout "${target_sha}"

  export CORE_API_IMAGE
  export MAINTENANCE_AGENT_IMAGE
  export MIGRATION_IMAGE
  CORE_API_IMAGE="$(core_api_image_for_sha "${target_sha}")"
  MAINTENANCE_AGENT_IMAGE="$(maintenance_image_for_sha "${target_sha}")"
  MIGRATION_IMAGE="$(migration_image_for_sha "${target_sha}")"

  docker image inspect "${CORE_API_IMAGE}" >/dev/null 2>&1 || build_release_images "${target_sha}"
  docker image inspect "${MAINTENANCE_AGENT_IMAGE}" >/dev/null 2>&1 || build_release_images "${target_sha}"
  docker image inspect "${MIGRATION_IMAGE}" >/dev/null 2>&1 || build_release_images "${target_sha}"

  local db_revision
  local target_head
  db_revision="$(current_db_revision | tr -d '[:space:]')"
  target_head="$(target_head_revision "${MIGRATION_IMAGE}" | tr -d '[:space:]')"
  if [ "${db_revision}" != "${target_head}" ]; then
    die "rollback is unsafe: database revision ${db_revision} does not match target application head ${target_head}; no Alembic downgrade was run"
  fi

  compose up -d core-api maintenance-agent
  wait_for_http_status "http://${CORE_API_LOOPBACK_HOST}:${CORE_API_LOOPBACK_PORT}/health/ready" 200 30 2
  record_current_release "${target_sha}"
  log "Rollback completed to ${target_sha}"
}

main "$@"
