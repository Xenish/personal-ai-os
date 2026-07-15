#!/bin/sh
set -eu

echo "Running Alembic migrations"
exec /app/.venv/bin/python -m alembic upgrade head
