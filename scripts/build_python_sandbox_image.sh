#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

IMAGE_NAME="${IMAGE_NAME:-personal-ai-os/python-safe-offline}"
IMAGE_TAG="${IMAGE_TAG:-local}"
FULL_TAG="${IMAGE_NAME}:${IMAGE_TAG}"

command -v docker >/dev/null 2>&1 || {
  printf 'missing required command: docker\n' >&2
  exit 1
}

docker buildx build \
  --load \
  --target python-safe-offline-sandbox \
  --tag "${FULL_TAG}" \
  --file "${REPO_ROOT}/deploy/docker/Dockerfile" \
  "${REPO_ROOT}"

image_id="$(docker image inspect --format '{{.Id}}' "${FULL_TAG}")"
case "${image_id}" in
  sha256:*)
    ;;
  *)
    printf 'unexpected local image id format: %s\n' "${image_id}" >&2
    exit 1
    ;;
esac

printf 'Built %s\n' "${FULL_TAG}" >&2
printf 'SANDBOX_IMAGE_REFERENCE=%s\n' "${image_id}"
