#!/bin/sh
set -eu

echo "Starting Personal AI OS Core API on ${API_HOST:-0.0.0.0}:${API_PORT:-8000}"
exec /app/.venv/bin/python -m uvicorn apps.core_api.main:app --host "${API_HOST:-0.0.0.0}" --port "${API_PORT:-8000}"
