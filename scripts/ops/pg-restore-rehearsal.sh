#!/usr/bin/env bash
# Restore the latest production backup into a throwaway Postgres and count rows.
#
# WHERE  On the Mac (or any workstation whose `aws` has full account credentials)
#        and NOT on the deploy host. The box's instance profile
#        `fermplot-beta-backup` deliberately grants only s3:PutObject and
#        s3:ListBucket, so `aws s3 cp s3://...` *down* returns AccessDenied there.
#        That asymmetry is the point: a compromised box cannot read the backups it
#        writes. Granting s3:GetObject to the instance role to make this runnable
#        on the box would give that property away.
# WHEN   On demand, and at least once a quarter. A backup nobody has restored is
#        not a backup - the whole value of this script is that it fails loudly
#        while it is still a rehearsal.
#
# It touches nothing that is running: the dump lands in a disposable
# postgres:16-alpine container that is removed on exit, success or failure.
#
# Set FERMPLOT_BACKUP_FILE=/path/to/dump.sql.gz to rehearse against a file you
# already have instead of downloading the newest object.
#
# See docs/ops/deploy-production.md for the backup side and the S3/IAM shape.

set -euo pipefail

BUCKET="${FERMPLOT_BACKUP_BUCKET:-fermplot-backups-695259538164}"
PREFIX="${FERMPLOT_BACKUP_PREFIX:-beta}"
CONTAINER="${FERMPLOT_REHEARSAL_CONTAINER:-fermplot-restore-rehearsal}"
POSTGRES_IMAGE="${FERMPLOT_REHEARSAL_IMAGE:-postgres:16-alpine}"
RESTORE_DB="fermplot_restore"

# The dump's ALTER ... OWNER TO and GRANT statements name the production roles.
# A plain pg_dump carries no CREATE ROLE, so these have to exist before the
# restore or every ownership line fails.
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
    # Keys are beta/YYYY-MM-DD.sql.gz, so lexical order is chronological order.
    log "finding the newest object under s3://$BUCKET/$PREFIX/"
    latest="$(aws s3 ls "s3://$BUCKET/$PREFIX/" | awk '{print $4}' | grep -E '\.sql\.gz$' | sort | tail -n 1)"
    [ -n "$latest" ] || { echo "no .sql.gz objects under s3://$BUCKET/$PREFIX/" >&2; exit 1; }
    log "downloading $latest"
    aws s3 cp "s3://$BUCKET/$PREFIX/$latest" "$DUMP" --only-show-errors
fi

# gzip -t before anything else: a truncated upload is the failure this rehearsal
# exists to catch, and catching it here says so plainly instead of as a psql
# syntax error two thousand statements in.
log "checking the archive is intact"
gzip -t "$DUMP"

log "starting a throwaway $POSTGRES_IMAGE as '$CONTAINER'"
docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
# No published port: everything below goes through `docker exec`, so this never
# competes with a local Postgres for 5432 and is not reachable off the host.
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
# ON_ERROR_STOP=1 turns the restore into a pass/fail test. Without it psql reports
# success after skipping every statement it could not run, which is the same
# non-answer as not rehearsing at all.
# -o /dev/null discards the result rows a dump's own SELECTs print (setval, and
# so on); errors still go to stderr, and ON_ERROR_STOP still stops on them.
gzip -dc "$DUMP" | docker exec -i "$CONTAINER" \
    psql -U postgres -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -q -o /dev/null

log "row counts in the restored database"
# Counting rows, not tables: a restore that produced an empty schema would satisfy
# every check above. These three are the identity and product spine - if they are
# populated, the dump carried real data.
docker exec -i "$CONTAINER" psql -U postgres -d "$RESTORE_DB" -v ON_ERROR_STOP=1 <<'SQL'
SELECT 'users' AS table_name, count(*) AS rows FROM public.users
UNION ALL SELECT 'workspaces', count(*) FROM public.workspaces
UNION ALL SELECT 'runs', count(*) FROM public.runs
ORDER BY table_name;
SQL

log "rehearsal passed; removing $CONTAINER"
