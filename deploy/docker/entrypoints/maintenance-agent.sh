#!/bin/sh
set -eu

echo "Starting Personal AI OS maintenance agent"
exec /app/.venv/bin/python -m apps.maintenance_agent.main
