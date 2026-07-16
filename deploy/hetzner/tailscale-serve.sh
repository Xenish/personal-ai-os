#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/hetzner/_common.sh
. "${SCRIPT_DIR}/_common.sh"

main() {
  require_command tailscale
  require_command jq
  load_env

  local action="${1:-configure}"
  case "${action}" in
    configure)
      tailscale status --json >/dev/null
      tailscale serve --bg "http://127.0.0.1:${CORE_API_LOOPBACK_PORT}"
      ;;
    status)
      ;;
    reset)
      tailscale serve reset
      ;;
    *)
      die "unsupported action: ${action}"
      ;;
  esac

  local dns_name
  dns_name="$(tailscale status --json | jq -r '.Self.DNSName' | sed 's/\.$//')"
  printf 'tailscale_dns=%s\n' "${dns_name}"
  printf 'tailscale_https=%s\n' "https://${dns_name}"
  tailscale serve status --json || tailscale serve status
}

main "$@"
