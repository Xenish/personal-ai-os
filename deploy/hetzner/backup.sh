#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/hetzner/_common.sh
. "${SCRIPT_DIR}/_common.sh"

create_artifact_manifest() {
  local root="$1"
  local manifest_path="$2"

  : > "${manifest_path}"
  if [ ! -d "${root}" ]; then
    return
  fi

  while IFS= read -r -d '' file_path; do
    local relative_path
    local size_bytes
    local sha256

    relative_path="${file_path#${root}/}"
    size_bytes="$(stat -c '%s' "${file_path}")"
    sha256="$(sha256sum "${file_path}" | awk '{print $1}')"
    printf '%s\t%s\t%s\n' "${sha256}" "${size_bytes}" "${relative_path}" >> "${manifest_path}"
  done < <(find "${root}" -type f -print0 | sort -z)
}

cleanup_tmp_dir() {
  local path="${1:-}"

  if [ -n "${path}" ] && [ -d "${path}" ]; then
    rm -rf -- "${path}"
  fi
}

main() {
  local tmp_dir=""
  local final_dir=""

  require_command docker
  require_command flock
  require_command pg_dump
  require_command pg_restore
  load_env
  ensure_directories
  if [ "${PERSONAL_AI_SKIP_BACKUP_LOCK:-0}" != "1" ]; then
    acquire_lock "${BACKUP_LOCK_FILE}" 8
  fi
  require_free_space "${HOST_BACKUPS_DIR}" "${MIN_BACKUP_FREE_SPACE_BYTES}" "backup directory"

  local timestamp
  timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
  tmp_dir="${HOST_BACKUPS_DIR}/.tmp-${timestamp}-$$"
  final_dir="${HOST_BACKUPS_DIR}/${timestamp}"
  mkdir -p "${tmp_dir}"

  trap 'cleanup_tmp_dir "${tmp_dir:-}"' EXIT

  compose up -d postgres >/dev/null
  wait_for_postgres_ready

  postgres_exec 'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --compress=9' > "${tmp_dir}/postgres.dump"
  pg_restore --list "${tmp_dir}/postgres.dump" >/dev/null
  current_db_revision_metadata > "${tmp_dir}/alembic_revision.txt"

  if [ -d "${HOST_ARTIFACTS_DIR}" ]; then
    tar -C "${HOST_ARTIFACTS_DIR}" -czf "${tmp_dir}/artifacts.tar.gz" .
  else
    tar -czf "${tmp_dir}/artifacts.tar.gz" --files-from /dev/null
  fi

  create_artifact_manifest "${HOST_ARTIFACTS_DIR}" "${tmp_dir}/artifacts.manifest.tsv"
  {
    printf 'created_at=%s\n' "${timestamp}"
    printf 'deployed_sha=%s\n' "$(current_release_sha 2>/dev/null || echo unknown)"
    printf 'artifact_file_count=%s\n' "$(find "${HOST_ARTIFACTS_DIR}" -type f 2>/dev/null | wc -l | tr -d '[:space:]')"
    printf 'artifact_total_size_bytes=%s\n' "$(find "${HOST_ARTIFACTS_DIR}" -type f -printf '%s\n' 2>/dev/null | awk '{sum += $1} END {print sum + 0}')"
  } > "${tmp_dir}/artifact-summary.txt"

  (
    cd "${tmp_dir}"
    sha256sum postgres.dump artifacts.tar.gz artifacts.manifest.tsv artifact-summary.txt alembic_revision.txt > checksums.sha256
  )

  mv "${tmp_dir}" "${final_dir}"
  trap - EXIT

  find "${HOST_BACKUPS_DIR}" -mindepth 1 -maxdepth 1 -type d -mtime "+${BACKUP_RETENTION_DAYS}" -exec rm -rf {} +
  log "Backup completed at ${final_dir}"
}

main "$@"
