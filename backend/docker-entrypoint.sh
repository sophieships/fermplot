#!/usr/bin/env sh
set -e

case "${WORKSPACE_ENFORCEMENT_ENABLED:-false}" in
  [Tt][Rr][Uu][Ee])
    WORKSPACE_ENFORCEMENT_ACTIVE=1
    ;;
  [Ff][Aa][Ll][Ss][Ee]|"")
    WORKSPACE_ENFORCEMENT_ACTIVE=0
    ;;
  *)
    echo "WORKSPACE_ENFORCEMENT_ENABLED must be 'true' or 'false'" >&2
    exit 1
    ;;
esac

case "${BOOTSTRAP_DEMO_DATA:-false}" in
  [Tt][Rr][Uu][Ee])
    BOOTSTRAP_DEMO_DATA_ACTIVE=1
    ;;
  [Ff][Aa][Ll][Ss][Ee]|"")
    BOOTSTRAP_DEMO_DATA_ACTIVE=0
    ;;
  *)
    echo "BOOTSTRAP_DEMO_DATA must be 'true' or 'false'" >&2
    exit 1
    ;;
esac

if [ "$BOOTSTRAP_DEMO_DATA_ACTIVE" = "1" ] && {
  [ "${ENV:-production}" != "development" ] || [ "$WORKSPACE_ENFORCEMENT_ACTIVE" != "1" ];
}; then
  echo "BOOTSTRAP_DEMO_DATA requires development workspace enforcement." >&2
  exit 1
fi

if [ "${SYNC_DEV_VENV:-0}" = "1" ]; then
  DEV_VENV="${UV_PROJECT_ENVIRONMENT:-/opt/fermplot-venv}"
  export UV_PROJECT_ENVIRONMENT="$DEV_VENV"
  export PATH="$DEV_VENV/bin:$PATH"

  if ! uv sync --frozen --check >/dev/null 2>&1; then
    echo "Development virtualenv is out of sync; running uv sync..."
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
    DATABASE_URL="$MIGRATION_DATABASE_URL" python -m alembic upgrade head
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
      if [ "$WORKSPACE_ENFORCEMENT_ACTIVE" = "1" ]; then
        echo "Workspace enforcement requires MIGRATION_DATABASE_URL." >&2
        exit 1
      fi
    else
      echo "Running Alembic migrations with DATABASE_URL..."
      python -m alembic upgrade head
    fi
  fi
else
  echo "Alembic not found; skipping migrations"
  if [ "$WORKSPACE_ENFORCEMENT_ACTIVE" = "1" ]; then
    echo "Workspace enforcement requires Alembic migrations." >&2
    exit 1
  fi
fi

if [ "${REPAIR_APP_DB_ROLE:-0}" = "1" ] && [ -n "$MIGRATION_DATABASE_URL" ] && [ -n "$DATABASE_URL" ]; then
  echo "Ensuring application database role..."
  python -m app.db.app_role
fi

if [ "$WORKSPACE_ENFORCEMENT_ACTIVE" = "1" ]; then
  echo "Validating workspace enforcement schema through DATABASE_URL..."
  python -m app.db.workspace_readiness
  if [ "${ENV:-production}" = "development" ]; then
    echo "Ensuring deterministic development personas..."
    python -m app.db.seeds.runner development
    if [ "$BOOTSTRAP_DEMO_DATA_ACTIVE" = "1" ]; then
      if [ -z "$MIGRATION_DATABASE_URL" ]; then
        echo "BOOTSTRAP_DEMO_DATA requires MIGRATION_DATABASE_URL." >&2
        exit 1
      fi
      echo "Ensuring development metric catalog..."
      DATABASE_URL="$MIGRATION_DATABASE_URL" python -m app.db.seeds.runner metrics
      echo "Ensuring Development Sandbox demo data..."
      python -m scripts.synth_data.demo_data bootstrap \
        --profile sandbox \
        --workspace development-sandbox \
        --actor local-docker-startup
      echo "Ensuring Fictional Company History preview data..."
      python -m scripts.synth_data.demo_data bootstrap \
        --profile company-preview \
        --workspace fictional-company-history \
        --actor local-docker-startup
    fi
  fi
fi

echo "Starting app: $@"
exec "$@"
