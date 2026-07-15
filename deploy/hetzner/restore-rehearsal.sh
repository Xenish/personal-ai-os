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
  acquire_lock "${BACKUP_LOCK_FILE}" 8

  local backup_dir="${1:-$(latest_backup_dir)}"
  [ -n "${backup_dir}" ] || die "no backup directory available"
  [ -d "${backup_dir}" ] || die "backup directory not found: ${backup_dir}"

  local rehearsal_id restore_db restore_dir temp_port temp_container network_name current_sha
  rehearsal_id="$(date -u +%Y%m%dT%H%M%SZ)-$$"
  restore_db="personal_ai_os_restore_${rehearsal_id//[-:TZ]/_}"
  restore_dir="${HOST_RESTORE_REHEARSALS_DIR}/${rehearsal_id}"
  temp_port="${RESTORE_REHEARSAL_PORT:-18080}"
  temp_container="personal-ai-restore-${rehearsal_id}"
  network_name="${PERSONAL_AI_PROJECT_NAME}_backend"
  current_sha="$(current_release_sha)"

  mkdir -p "${restore_dir}/artifacts"
  trap 'docker rm -f "${temp_container}" >/dev/null 2>&1 || true; postgres_exec "PGPASSWORD=\"\$POSTGRES_PASSWORD\" dropdb --if-exists ${restore_db}" >/dev/null 2>&1 || true; rm -rf "${restore_dir}"' EXIT

  postgres_exec "PGPASSWORD=\"\$POSTGRES_PASSWORD\" createdb -U \"\$POSTGRES_USER\" ${restore_db}"
  compose exec -T postgres sh -c "PGPASSWORD=\"\$POSTGRES_PASSWORD\" pg_restore -U \"\$POSTGRES_USER\" -d ${restore_db}" < "${backup_dir}/postgres.dump"
  tar -C "${restore_dir}/artifacts" -xzf "${backup_dir}/artifacts.tar.gz"

  "${SCRIPT_DIR}/integrity-check.sh" --backup-dir "${backup_dir}"
  "${SCRIPT_DIR}/integrity-check.sh" --artifact-root "${restore_dir}/artifacts" --manifest "${backup_dir}/artifacts.manifest.tsv"

  docker run -d \
    --name "${temp_container}" \
    --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
    --network "${network_name}" \
    -p "127.0.0.1:${temp_port}:8000" \
    -e APP_ENV=staging \
    -e API_HOST=0.0.0.0 \
    -e API_PORT=8000 \
    -e DATABASE_URL="postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${restore_db}" \
    -e ALEMBIC_DATABASE_URL="postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${restore_db}" \
    -e ADMIN_API_TOKEN="${ADMIN_API_TOKEN}" \
    -e CORE_API_BASE_URL="http://127.0.0.1:${temp_port}" \
    -e ALLOWED_HOSTS="127.0.0.1,localhost" \
    -e CORS_ALLOWED_ORIGINS= \
    -e TRUSTED_PROXY_COUNT=0 \
    -e LOG_LEVEL="${LOG_LEVEL}" \
    -e ARTIFACT_STORAGE_ROOT=/var/lib/personal-ai-os/artifacts \
    -v "${restore_dir}/artifacts:/var/lib/personal-ai-os/artifacts:ro" \
    "$(core_api_image_for_sha "${current_sha}")" >/dev/null

  wait_for_http_status "http://127.0.0.1:${temp_port}/health/ready" 200 30 2
  printf 'verified_at=%s\n' "$(date -u +%Y%m%dT%H%M%SZ)" > "${backup_dir}/restore-rehearsal.ok"
  log "Restore rehearsal succeeded for ${backup_dir}"
}

main "$@"
