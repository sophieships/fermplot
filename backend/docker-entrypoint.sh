#!/usr/bin/env sh
set -e

# Run database migrations if Alembic is available
if command -v alembic >/dev/null 2>&1; then
  echo "Running Alembic migrations..."
  alembic upgrade head || echo "Alembic upgrade failed or no migrations to apply"
else
  echo "Alembic not found; skipping migrations"
fi

echo "Starting app: $@"
exec "$@"

