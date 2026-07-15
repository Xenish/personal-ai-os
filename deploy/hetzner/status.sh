#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/hetzner/_common.sh
. "${SCRIPT_DIR}/_common.sh"

main() {
  require_command docker
  load_env

  printf 'deployed_sha=%s\n' "$(current_release_sha 2>/dev/null || echo unknown)"
  printf 'health_live=%s\n' "$(http_status "http://${CORE_API_LOOPBACK_HOST}:${CORE_API_LOOPBACK_PORT}/health/live")"
  printf 'health_ready=%s\n' "$(http_status "http://${CORE_API_LOOPBACK_HOST}:${CORE_API_LOOPBACK_PORT}/health/ready")"
  printf 'postgres_health=%s\n' "$(postgres_exec 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1 && echo healthy || echo unhealthy' 2>/dev/null || echo unavailable)"
  printf 'artifact_free_bytes=%s\n' "$(available_bytes "${HOST_ARTIFACTS_DIR}")"
  printf 'backup_free_bytes=%s\n' "$(available_bytes "${HOST_BACKUPS_DIR}")"
  printf 'last_backup=%s\n' "$(basename "$(latest_backup_dir 2>/dev/null || echo none)")"

  printf '\n[containers]\n'
  compose ps

  if command -v tailscale >/dev/null 2>&1; then
    printf '\n[tailscale]\n'
    tailscale status --json 2>/dev/null | jq -r '.BackendState, .Self.DNSName' || tailscale status
    printf '\n[tailscale-serve]\n'
    tailscale serve status --json 2>/dev/null || tailscale serve status || true
  fi
}

main "$@"
