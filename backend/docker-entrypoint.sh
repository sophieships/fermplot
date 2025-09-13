#!/usr/bin/env sh
set -e

# Run database migrations if Alembic is available (module form avoids console scripts)
if python - <<'PY' >/dev/null 2>&1
import importlib.util, sys
sys.exit(0 if importlib.util.find_spec('alembic') else 1)
PY
then
  echo "Running Alembic migrations..."
  python -m alembic upgrade head || echo "Alembic upgrade failed or no migrations to apply"
else
  echo "Alembic not found; skipping migrations"
fi

echo "Starting app: $@"
exec "$@"

