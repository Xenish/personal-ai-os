#!/bin/sh
set -eu

COMPOSE_FILE="deploy/compose/local-staging.simulation.compose.yml"
PROJECT_NAME="personal-ai-os-cloud-foundation"

export APP_ENV="development"
export API_PORT="8000"
export DATABASE_URL="postgresql+asyncpg://personal_ai_os:change_me@postgres:5432/personal_ai_os"
export ALEMBIC_DATABASE_URL="postgresql+asyncpg://personal_ai_os:change_me@postgres:5432/personal_ai_os"
export ADMIN_API_TOKEN="local-staging-admin-token"
export CORE_API_BASE_URL="http://localhost:18000"
export ALLOWED_HOSTS="localhost,127.0.0.1,testserver"
export CORS_ALLOWED_ORIGINS="http://localhost:3000"
export TRUSTED_PROXY_COUNT="0"
export ARTIFACT_STORAGE_ROOT="/var/lib/personal-ai-os/artifacts"

cleanup() {
  docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" down -v --remove-orphans >/dev/null 2>&1 || true
  docker rm -f cfv1-no-migrate-postgres cfv1-no-migrate-api >/dev/null 2>&1 || true
  docker network rm cfv1-no-migrate >/dev/null 2>&1 || true
}

wait_for_http() {
  url="$1"
  expected_status="$2"
  attempts="${3:-30}"
  i=0
  while [ "$i" -lt "$attempts" ]; do
    status="$(python3 - "$url" <<'PY'
import sys
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

url = sys.argv[1]
try:
    with urlopen(url, timeout=2) as response:
        print(response.status)
except HTTPError as exc:
    print(exc.code)
except URLError:
    print("000")
except OSError:
    print("000")
PY
)"
    if [ "$status" = "$expected_status" ]; then
      return 0
    fi
    i=$((i + 1))
    sleep 2
  done
  echo "Timed out waiting for ${url} to return ${expected_status}" >&2
  return 1
}

cleanup
trap cleanup EXIT

docker build -f deploy/docker/Dockerfile --target core-api -t personal-ai-os/core-api:smoke .
docker build -f deploy/docker/Dockerfile --target maintenance-agent -t personal-ai-os/maintenance-agent:smoke .
docker build -f deploy/docker/Dockerfile --target migration-job -t personal-ai-os/migration-job:smoke .

docker run --rm --entrypoint /bin/sh personal-ai-os/core-api:smoke -c 'test "$(id -u)" != "0"'
docker run --rm --entrypoint /bin/sh personal-ai-os/core-api:smoke -c 'test ! -f /app/.env'
docker run --rm --entrypoint /bin/sh personal-ai-os/core-api:smoke -c 'test -d /var/lib/personal-ai-os/artifacts'

docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" up -d postgres
docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" run --rm migration
docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" up -d core-api maintenance-agent

wait_for_http "http://127.0.0.1:18000/health/live" "200"
wait_for_http "http://127.0.0.1:18000/health/ready" "200"

docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" exec -T core-api /bin/sh -c \
  'echo persisted > /var/lib/personal-ai-os/artifacts/persist-check.txt'
docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" up -d --force-recreate core-api
wait_for_http "http://127.0.0.1:18000/health/ready" "200"
docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" exec -T core-api /bin/sh -c \
  'grep -q persisted /var/lib/personal-ai-os/artifacts/persist-check.txt'

docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" stop postgres
wait_for_http "http://127.0.0.1:18000/health/ready" "503"
docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" start postgres
wait_for_http "http://127.0.0.1:18000/health/ready" "200"

api_container_id="$(docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" ps -a -q core-api)"
docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" stop -t 15 core-api
test "$(docker inspect -f '{{.State.ExitCode}}' "${api_container_id}")" = "0"
docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" start core-api
wait_for_http "http://127.0.0.1:18000/health/ready" "200"

test "$(docker inspect -f '{{.Config.User}}' "${api_container_id}")" = "10001:10001"
maintenance_container_id="$(docker compose -p "${PROJECT_NAME}" -f "${COMPOSE_FILE}" ps -q maintenance-agent)"
test -n "${maintenance_container_id}"

docker network create cfv1-no-migrate >/dev/null
docker run -d --name cfv1-no-migrate-postgres --network cfv1-no-migrate \
  -e POSTGRES_DB=personal_ai_os \
  -e POSTGRES_USER=personal_ai_os \
  -e POSTGRES_PASSWORD=change_me \
  postgres:16-alpine >/dev/null
sleep 8
docker run -d --name cfv1-no-migrate-api --network cfv1-no-migrate -p 18001:8000 \
  -e APP_ENV=development \
  -e API_HOST=0.0.0.0 \
  -e API_PORT=8000 \
  -e DATABASE_URL=postgresql+asyncpg://personal_ai_os:change_me@cfv1-no-migrate-postgres:5432/personal_ai_os \
  -e ALEMBIC_DATABASE_URL=postgresql+asyncpg://personal_ai_os:change_me@cfv1-no-migrate-postgres:5432/personal_ai_os \
  -e ADMIN_API_TOKEN=local-staging-admin-token \
  -e CORE_API_BASE_URL=http://localhost:18001 \
  -e ARTIFACT_STORAGE_ROOT=/var/lib/personal-ai-os/artifacts \
  personal-ai-os/core-api:smoke >/dev/null
wait_for_http "http://127.0.0.1:18001/health/live" "200"
docker exec cfv1-no-migrate-postgres psql -U personal_ai_os -d personal_ai_os -tAc \
  "SELECT to_regclass('public.alembic_version') IS NULL" | grep -q t
