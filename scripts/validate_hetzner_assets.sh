#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMP_ENV="$(mktemp)"
TEMP_JSON="$(mktemp)"

cleanup() {
  rm -f "${TEMP_ENV}" "${TEMP_JSON}"
}
trap cleanup EXIT

cat > "${TEMP_ENV}" <<'EOF'
PERSONAL_AI_ENV_FILE=/etc/personal-ai/staging.env
PERSONAL_AI_PROJECT_NAME=personal-ai-staging
HOST_ARTIFACTS_DIR=/srv/personal-ai/artifacts
CORE_API_IMAGE=personal-ai-os/core-api:test-sha
MAINTENANCE_AGENT_IMAGE=personal-ai-os/maintenance-agent:test-sha
MIGRATION_IMAGE=personal-ai-os/migration-job:test-sha
POSTGRES_DB=personal_ai_os
POSTGRES_USER=personal_ai_os
POSTGRES_PASSWORD=replace-with-strong-db-password
CORE_API_LOOPBACK_HOST=127.0.0.1
CORE_API_LOOPBACK_PORT=8000
EOF

docker compose \
  --profile migration \
  --env-file "${TEMP_ENV}" \
  -f "${ROOT_DIR}/deploy/hetzner/compose.yml" \
  config \
  --format json \
  --no-env-resolution > "${TEMP_JSON}"

python3 - "${TEMP_JSON}" <<'PY'
import json
import sys

with open(sys.argv[1], "r", encoding="utf-8") as handle:
    config = json.load(handle)

services = config["services"]
assert set(services) == {"postgres", "migration", "core-api", "maintenance-agent"}

core_api = services["core-api"]
ports = core_api.get("ports", [])
assert len(ports) == 1
assert ports[0]["host_ip"] == "127.0.0.1"
assert ports[0]["published"] == "8000"
assert ports[0]["target"] == 8000

assert "ports" not in services["postgres"]
assert "ports" not in services["maintenance-agent"]

for service in services.values():
    assert service.get("privileged") is not True
    assert service.get("network_mode") != "host"
    for volume in service.get("volumes", []):
        source = str(volume.get("source", ""))
        target = str(volume.get("target", ""))
        assert source != "/var/run/docker.sock"
        assert target != "/var/run/docker.sock"

assert any(volume.get("type") == "bind" for volume in core_api.get("volumes", []))
assert any(volume.get("type") == "volume" and volume.get("source") == "postgres_data" for volume in services["postgres"].get("volumes", []))
assert services["migration"]["restart"] == "no"
assert services["core-api"]["read_only"] is True
assert services["maintenance-agent"]["read_only"] is True
assert services["core-api"]["logging"]["options"]["max-size"] == "10m"
assert services["core-api"]["logging"]["options"]["max-file"] == "3"
PY
