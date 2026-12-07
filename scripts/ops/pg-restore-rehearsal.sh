#!/usr/bin/env bash
# Restore the newest production backup into a throwaway Postgres and count rows. Run from a
# workstation, not the deploy host: the instance profile deliberately lacks s3:GetObject so a
# compromised box cannot read the backups it writes; do not grant it. FERMPLOT_BACKUP_FILE=path
# rehearses a local dump instead of downloading.

set -euo pipefail

BUCKET="${FERMPLOT_BACKUP_BUCKET:-}"
PREFIX="${FERMPLOT_BACKUP_PREFIX:-alpha}"
CONTAINER="${FERMPLOT_REHEARSAL_CONTAINER:-fermplot-restore-rehearsal}"
POSTGRES_IMAGE="${FERMPLOT_REHEARSAL_IMAGE:-postgres:16-alpine}"
RESTORE_DB="fermplot_restore"

# The dump's OWNER TO / GRANT statements name the production roles and a plain pg_dump
# carries no CREATE ROLE, so they must exist before the restore.
OWNER_ROLE="${FERMPLOT_OWNER_ROLE:-fermplot}"
APP_ROLE="${FERMPLOT_APP_ROLE:-fermplot_app}"

WORK_DIR=""

cleanup() {
    local status=$?
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
    [ -n "$WORK_DIR" ] && rm -rf "$WORK_DIR"
    return "$status"
}
trap cleanup EXIT

log() {
    printf '==> %s\n' "$*"
}

WORK_DIR="$(mktemp -d)"
DUMP="$WORK_DIR/backup.sql.gz"

if [ -n "${FERMPLOT_BACKUP_FILE:-}" ]; then
    log "using local dump $FERMPLOT_BACKUP_FILE"
    cp "$FERMPLOT_BACKUP_FILE" "$DUMP"
else
    account="$(aws sts get-caller-identity --query Account --output text)" \
        || { echo "aws sts get-caller-identity failed" >&2; exit 1; }
    [[ "$account" =~ ^[0-9]{12}$ ]] || { echo "aws sts get-caller-identity returned no account id" >&2; exit 1; }
    BUCKET="${BUCKET:-fermplot-backups-$account}"
    # s3 cp and s3 ls cannot check the bucket owner, so check it before the first read.
    aws s3api head-bucket --bucket "$BUCKET" --expected-bucket-owner "$account" \
        || { echo "bucket $BUCKET is missing or not owned by the caller's account" >&2; exit 1; }
    # A suffixed dump can be newer than the nightly dump from the same day.
    log "finding the newest object under s3://$BUCKET/$PREFIX/"
    latest="$(TZ=UTC aws s3 ls "s3://$BUCKET/$PREFIX/" \
        | LC_ALL=C sort -k1,1 -k2,2 \
        | awk '$4 ~ /\.sql\.gz$/ { latest = $4 } END { print latest }')"
    [ -n "$latest" ] || { echo "no .sql.gz objects under s3://$BUCKET/$PREFIX/" >&2; exit 1; }
    log "downloading $latest"
    aws s3 cp "s3://$BUCKET/$PREFIX/$latest" "$DUMP" --only-show-errors
fi

# gzip -t first: a truncated upload must fail here, not as a psql syntax error thousands of statements in.
log "checking the archive is intact"
gzip -t "$DUMP"

log "starting a throwaway $POSTGRES_IMAGE as '$CONTAINER'"
docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
# No published port: nothing here competes with a local Postgres on 5432.
docker run -d --name "$CONTAINER" -e POSTGRES_PASSWORD=rehearsal "$POSTGRES_IMAGE" >/dev/null

log "waiting for it to accept connections"
ready=""
for _ in $(seq 1 60); do
    if docker exec "$CONTAINER" pg_isready -U postgres >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done
[ -n "$ready" ] || { echo "$CONTAINER never became ready" >&2; exit 1; }

log "creating roles $OWNER_ROLE and $APP_ROLE and database $RESTORE_DB"
docker exec -i "$CONTAINER" psql -U postgres -v ON_ERROR_STOP=1 -q <<SQL
CREATE ROLE "$OWNER_ROLE" WITH LOGIN PASSWORD 'rehearsal';
CREATE ROLE "$APP_ROLE" WITH LOGIN PASSWORD 'rehearsal';
CREATE DATABASE "$RESTORE_DB" OWNER "$OWNER_ROLE";
SQL

log "restoring"
# ON_ERROR_STOP=1: without it psql reports success after skipping statements it could not run.
# -o /dev/null drops the rows a dump's own SELECTs print; errors still reach stderr.
gzip -dc "$DUMP" | docker exec -i "$CONTAINER" \
    psql -U postgres -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -q -o /dev/null

log "row counts in the restored database"
# Rows, not tables: a restore that produced an empty schema passes every check above.
docker exec -i "$CONTAINER" psql -U postgres -d "$RESTORE_DB" -v ON_ERROR_STOP=1 <<'SQL'
SELECT 'users' AS table_name, count(*) AS rows FROM public.users
UNION ALL SELECT 'workspaces', count(*) FROM public.workspaces
UNION ALL SELECT 'runs', count(*) FROM public.runs
ORDER BY table_name;
SQL

log "rehearsal passed; removing $CONTAINER"
