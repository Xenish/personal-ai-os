#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/hetzner/_common.sh
. "${SCRIPT_DIR}/_common.sh"

main() {
  require_command docker
  require_command git
  require_command flock
  load_env
  ensure_directories
  acquire_lock "${DEPLOY_LOCK_FILE}" 9
  require_free_space "${HOST_ARTIFACTS_DIR}" "${MIN_ARTIFACT_FREE_SPACE_BYTES}" "artifact directory"
  require_free_space "${HOST_BACKUPS_DIR}" "${MIN_BACKUP_FREE_SPACE_BYTES}" "backup directory"

  local git_ref="${1:-HEAD}"
  local git_sha
  git_sha="$(git_sha_for_ref "${git_ref}")"

  ensure_release_checkout "${git_sha}"
  build_release_images "${git_sha}"

  log "Taking pre-deploy application backup"
  PERSONAL_AI_SKIP_BACKUP_LOCK=1 "${SCRIPT_DIR}/backup.sh"

  export CORE_API_IMAGE
  export MAINTENANCE_AGENT_IMAGE
  export MIGRATION_IMAGE
  CORE_API_IMAGE="$(core_api_image_for_sha "${git_sha}")"
  MAINTENANCE_AGENT_IMAGE="$(maintenance_image_for_sha "${git_sha}")"
  MIGRATION_IMAGE="$(migration_image_for_sha "${git_sha}")"

  compose up -d postgres
  compose --profile migration run --rm migration
  compose up -d core-api maintenance-agent

  wait_for_http_status "http://${CORE_API_LOOPBACK_HOST}:${CORE_API_LOOPBACK_PORT}/health/live" 200 30 2
  wait_for_http_status "http://${CORE_API_LOOPBACK_HOST}:${CORE_API_LOOPBACK_PORT}/health/ready" 200 30 2

  record_current_release "${git_sha}"
  log "Deployment completed for ${git_sha}"
}

main "$@"
