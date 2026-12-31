#!/usr/bin/env sh
set -e

case "${DEV_DATA_PROFILE-none}" in
  none|minimal|demo|scale)
    DEV_DATA_PROFILE_ACTIVE="${DEV_DATA_PROFILE-none}"
    ;;
  *)
    echo "DEV_DATA_PROFILE must be one of: none, minimal, demo, scale" >&2
    exit 1
    ;;
esac

if [ "$DEV_DATA_PROFILE_ACTIVE" != "none" ]; then
  if [ "${ENV:-production}" != "development" ]; then
    echo "DEV_DATA_PROFILE=$DEV_DATA_PROFILE_ACTIVE requires ENV=development." >&2
    exit 1
  fi
  if [ -z "${MIGRATION_DATABASE_URL:-}" ]; then
    echo "DEV_DATA_PROFILE=$DEV_DATA_PROFILE_ACTIVE requires MIGRATION_DATABASE_URL." >&2
    exit 1
  fi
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
      echo "DATABASE_URL uses fermplot_app; set MIGRATION_DATABASE_URL to run migrations with the owner role." >&2
      exit 1
    else
      echo "Running Alembic migrations with DATABASE_URL..."
      python -m alembic upgrade head
    fi
  fi
else
  echo "Alembic not found; migrations cannot run." >&2
  exit 1
fi

if [ "${REPAIR_APP_DB_ROLE:-0}" = "1" ] && [ -n "$MIGRATION_DATABASE_URL" ] && [ -n "$DATABASE_URL" ]; then
  echo "Ensuring application database role..."
  python -m app.db.app_role
fi

# The bioprocess metric catalog is global reference data, not identity seeding: it
# is byte-identical in every environment and every ingestion resolves CSV columns
# against it. Seeding it only under ENV=development left production with an empty
# `measurement_types`, so normalize skipped every parsed row while the job still
# reported success. Runs through the owner DSN when one is configured, matching
# migrations. The seed inserts missing metrics and never changes an existing one.
echo "Ensuring the global bioprocess metric catalog..."
starter=
if [ "${ENV:-production}" = "development" ] || [ "${FERMPLOT_LAB_INSTALL:-0}" = 1 ]; then
  starter=--starter
fi
if [ -n "${MIGRATION_DATABASE_URL:-}" ]; then
  DATABASE_URL="$MIGRATION_DATABASE_URL" python -m app.db.seeds.runner metrics ${starter:+"$starter"}
else
  python -m app.db.seeds.runner metrics ${starter:+"$starter"}
fi

echo "Validating workspace enforcement schema through DATABASE_URL..."
python -m app.db.workspace_readiness
# Identity seeding is development-only on purpose. A production database gets
# its first administrator from an explicit operator command that must never run
# unattended: python -m app.db.bootstrap_admin
if [ "${ENV:-production}" = "development" ]; then
  # --fill: a plan refuses to run in full on a catalogue that a later plan or a migration
  # has already changed.
  for plan in ${DEV_CANONICAL_UNIT_PLANS:-}; do
    echo "Ensuring the canonical units of $plan..."
    python -m app.db.adopt_canonical_units --plan "$plan" --actor "Dev" --apply --fill
  done

  echo "Ensuring deterministic development personas..."
  python -m app.db.seeds.runner development

  if [ "$DEV_DATA_PROFILE_ACTIVE" != "none" ]; then
    echo "Ensuring Development Sandbox demo data..."
    python -m scripts.synth_data.demo_data bootstrap \
      --profile sandbox \
      --workspace development-sandbox \
      --actor local-docker-startup
  fi
  if [ "$DEV_DATA_PROFILE_ACTIVE" = "demo" ]; then
    echo "Ensuring Fictional Company History preview data..."
    python -m scripts.synth_data.demo_data bootstrap \
      --profile company-preview \
      --workspace fictional-company-history \
      --actor local-docker-startup
  elif [ "$DEV_DATA_PROFILE_ACTIVE" = "scale" ]; then
    echo "Ensuring Fictional Company History scale data..."
    python -m scripts.synth_data.demo_data bootstrap \
      --profile company-full \
      --workspace fictional-company-history \
      --actor local-docker-startup
  fi
fi

echo "Starting app: $@"
exec "$(dirname "$0")/drop-owner-credentials.sh" "$@"
