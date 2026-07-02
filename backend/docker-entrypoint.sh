#!/usr/bin/env sh
set -e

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

if [ "${REPAIR_APP_DB_ROLE:-0}" = "1" ] && [ -n "$MIGRATION_DATABASE_URL" ] && [ -n "$DATABASE_URL" ]; then
  echo "Ensuring application database role..."
  python -m app.db.app_role
fi

echo "Starting app: $@"
exec "$@"
