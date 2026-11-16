#!/usr/bin/env bash
# Undo the newest migration on the box (docs/ops/deploy-production.md (h)): put back the
# database copy that deploy.sh took before it migrated, and the tag that copy ran.
#   undo-migration.sh [--yes]
# Without --yes it prints what it would do and changes nothing. The migrated database is
# kept as <database>_failed_<time>. The run detaches from the terminal and logs to
# ~/undo-migration-<time>.log.

set -euo pipefail

# A value exported in the operator's shell would outrank the env file's.
unset COMPOSE_PROJECT_NAME FERMPLOT_DATA_ROOT IMAGE_TAG NGINX_HOST_PORT CONTAINER_PREFIX

SCRIPT="$(readlink -f "$0")"
DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
export FERMPLOT_DEPLOY_DIR="$DEPLOY_DIR"
export FERMPLOT_ENV_FILE="${FERMPLOT_ENV_FILE:-.env.prod}"
WRITERS=(backend worker)

die() {
    echo "undo-migration: $*" >&2
    exit 1
}

cd "$DEPLOY_DIR"

compose() {
    docker compose --env-file "$FERMPLOT_ENV_FILE" -f docker-compose.base.yml -f docker-compose.prod.yml "$@"
}

env_value() {
    awk -F= -v key="$1" '$1 == key { value = substr($0, length(key) + 2) } END { print value }' "$FERMPLOT_ENV_FILE"
}

sql() {
    compose exec -T db psql -U "$(env_value POSTGRES_USER)" -d "${2:-postgres}" -v ON_ERROR_STOP=1 -XAtq -c "$1"
}

databases_named() {
    sql "SELECT datname FROM pg_database WHERE starts_with(datname, '$1') ORDER BY datname"
}

set_env_value() {
    local file="$1" key="$2" value="$3" temporary
    temporary="$(umask 077 && mktemp "$file.XXXXXX")"
    awk -F= -v key="$key" -v value="$value" \
        '$1 == key { if (!done) print key "=" value; done = 1; next } { print } END { if (!done) print key "=" value }' \
        "$file" > "$temporary"
    mv -f "$temporary" "$file"
}

missing_images() {
    local image
    IMAGE_TAG="$1" compose config --images | sort -u | while read -r image; do
        docker image inspect "$image" > /dev/null 2>&1 || printf '%s ' "$image"
    done
}

health() {
    local port deadline=$((SECONDS + 120)) root me
    port="$(env_value NGINX_HOST_PORT)"
    port="${port:-8080}"
    while :; do
        root="$(curl -sL -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/" || true)"
        me="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/api/auth/me" || true)"
        if [ "$root" = 200 ] && [ "$me" = 401 ]; then
            echo "127.0.0.1:$port: / $root, /api/auth/me $me"
            return 0
        fi
        if [ "$SECONDS" -ge "$deadline" ]; then
            echo "127.0.0.1:$port: / $root, /api/auth/me $me after 120 s" >&2
            return 1
        fi
        sleep 2
    done
}

database="$(env_value POSTGRES_DB)"
[[ "$database" =~ ^[a-z_][a-z0-9_]*$ ]] || die "POSTGRES_DB '$database' is not a plain lower-case name"

copy="$(databases_named "${database}_premigration_" | tail -n 1)"
[ -n "$copy" ] || die "there is no copy of $database from before a migration. The other way back is a restore from a backup (docs/ops/deploy-production.md (i)); nothing was changed."
note="$(sql "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '$copy'")"
tag="$(sed -n 's/^image_tag=\([^ ]*\) .*/\1/p' <<< "$note")"
from="$(sed -n 's/.* from=\([^ ]*\) .*/\1/p' <<< "$note")"
[[ "$tag" =~ ^[A-Za-z0-9._-]+$ ]] || die "$copy does not record the tag it ran; nothing was changed"
stamp="$(sql "SELECT version_num FROM alembic_version" "$database" 2> /dev/null || true)"
[ "$stamp" != "$from" ] || die "$database is at $from, the revision $copy holds, so there is no migration to undo. Deploy $tag again instead; nothing was changed."
live_tag="$(env_value IMAGE_TAG)"
failed="${database}_failed_$(date -u +%Y%m%d_%H%M%S)"

if [ -z "${FERMPLOT_DETACHED:-}" ]; then
    echo "$copy holds $database at $from, as $tag ran it."
    echo "The undo stops the writers, keeps $database (at ${stamp:-no revision}, with every write since the copy) as ${database}_failed_<time>, puts $copy in its place and starts $tag."
fi
[ "${1:-}" = "--yes" ] || die "pass --yes to do it; nothing was changed"
if [ -z "${FERMPLOT_DETACHED:-}" ]; then
    exec "$(dirname "$SCRIPT")/detached.sh" "undo-migration-$(date -u +%Y%m%dT%H%M%SZ)" "$SCRIPT" --yes
fi

if [ -n "$(missing_images "$tag")" ]; then
    IMAGE_TAG="$tag" compose pull
fi

started=$SECONDS
trap '[ $? -eq 0 ] || echo "undo-migration: stopped before it finished; the writers may be stopped. Read the lines above, then run it again or run ./scripts/ops/deploy.sh." >&2' EXIT
compose stop "${WRITERS[@]}"
running="$(compose ps --status running --services "${WRITERS[@]}")"
[ -z "$running" ] || die "still running: $running"
sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$database', '$copy') AND pid <> pg_backend_pid()" > /dev/null
# One transaction: a stop between the two renames would leave no database under the live name.
sql "ALTER DATABASE $database RENAME TO $failed; ALTER DATABASE $copy RENAME TO $database; COMMENT ON DATABASE $database IS NULL"
set_env_value "$FERMPLOT_ENV_FILE" IMAGE_TAG "$tag"

kind="$(FERMPLOT_SKIP_PULL=1 "$(dirname "$SCRIPT")/deploy.sh" --classify | tail -n 1)"
[ "$kind" = code-only ] || die "$tag is a $kind release against the database that was put back, so nothing was started. $failed holds the migrated database and $live_tag ran it."
FERMPLOT_SKIP_PULL=1 "$(dirname "$SCRIPT")/deploy.sh"
health
trap - EXIT

for old in $(databases_named "${database}_failed_"); do
    if [ "$old" != "$failed" ]; then
        sql "DROP DATABASE $old"
        echo "Dropped the older $old"
    fi
done
echo "Put $database back as it was before the migration, on $tag. The migrated database is $failed and $live_tag ran it."
echo "Drop it when it is no longer needed: docker compose --env-file $FERMPLOT_ENV_FILE -f docker-compose.base.yml -f docker-compose.prod.yml exec db psql -U $(env_value POSTGRES_USER) -d postgres -c 'DROP DATABASE $failed'"
echo "Downtime: $((SECONDS - started)) s"
