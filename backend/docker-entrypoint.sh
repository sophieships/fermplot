#!/usr/bin/env sh
set -e

if [ "${SYNC_DEV_VENV:-0}" = "1" ]; then
  DEV_VENV="${UV_PROJECT_ENVIRONMENT:-/opt/fermplot-venv}"
  export UV_PROJECT_ENVIRONMENT="$DEV_VENV"
  export PATH="$DEV_VENV/bin:$PATH"

  if ! python - <<'PY' >/dev/null 2>&1
import importlib.util
import sys

required_modules = ("alembic", "psycopg", "uvicorn")
missing = [
    module_name
    for module_name in required_modules
    if importlib.util.find_spec(module_name) is None
]
sys.exit(1 if missing else 0)
PY
  then
    echo "Development virtualenv missing dependencies; running uv sync..."
    UV_COMPILE_BYTECODE=0 uv sync --frozen
    hash -r 2>/dev/null || true
  fi
fi

# Run database migrations if Alembic is available (module form avoids console scripts)
if python - <<'PY' >/dev/null 2>&1
import importlib.util, sys
sys.exit(0 if importlib.util.find_spec('alembic') else 1)
PY
then
  if [ -n "$MIGRATION_DATABASE_URL" ]; then
    echo "Running Alembic migrations with MIGRATION_DATABASE_URL..."
    DATABASE_URL="$MIGRATION_DATABASE_URL" python -m alembic upgrade head || \
      echo "Alembic upgrade failed or no migrations to apply"
  else
    DB_USER="$(python - <<'PY'
import os
from urllib.parse import urlparse
parsed = urlparse(os.getenv("DATABASE_URL", ""))
print(parsed.username or "")
PY
)"
    if [ "$DB_USER" = "fermplot_app" ]; then
      echo "Skipping Alembic migrations: DATABASE_URL uses fermplot_app."
      echo "Set MIGRATION_DATABASE_URL to run migrations with owner role."
    else
      echo "Running Alembic migrations with DATABASE_URL..."
      python -m alembic upgrade head || echo "Alembic upgrade failed or no migrations to apply"
    fi
  fi
else
  echo "Alembic not found; skipping migrations"
fi

echo "Starting app: $@"
exec "$@"
