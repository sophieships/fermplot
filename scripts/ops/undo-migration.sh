#!/usr/bin/env bash
# Undo the newest migration on the box (docs/ops/deploy-production.md#rollback): put back the
# database copy that deploy.sh took before it migrated, and the tag that copy ran.
#   undo-migration.sh [--copy-tag | --yes [release-archive]]
# Without --yes it prints what it would do and changes nothing. The migrated database is
# kept as <database>_failed_<time>. The run detaches from the terminal and logs to
# ~/undo-migration-<time>.log.

set -euo pipefail

# A value exported in the operator's shell would outrank the env file's.
unset COMPOSE_PROJECT_NAME FERMPLOT_DATA_ROOT IMAGE_TAG NGINX_HOST_PORT CONTAINER_PREFIX

SCRIPT="$(readlink -f "$0")"
SCRIPT_DIR="$(dirname "$SCRIPT")"
DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
export FERMPLOT_DEPLOY_DIR="$DEPLOY_DIR"
export FERMPLOT_ENV_FILE="${FERMPLOT_ENV_FILE:-.env.prod}"
WRITERS=(backend worker)

die() {
    echo "undo-migration: $*" >&2
    exit 1
}

# shellcheck source=scripts/ops/deploy-lock.sh
. "$SCRIPT_DIR/deploy-lock.sh"
cd "$DEPLOY_DIR"

compose() {
    docker compose --project-directory "$PWD" --env-file "$FERMPLOT_ENV_FILE" \
        -f "$COMPOSE_DIR/docker-compose.base.yml" -f "$COMPOSE_DIR/docker-compose.prod.yml" "$@"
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

worker_healthy() {
    local worker before after format='{{.State.Status}} {{.RestartCount}} {{.State.StartedAt}}'
    worker="$(compose ps --all --quiet worker)" || return 1
    [ -n "$worker" ] || return 1
    before="$(docker inspect --format "$format" "$worker")" || return 1
    [[ "$before" =~ ^running\ 0\ [^[:space:]]+$ ]] || return 1
    sleep 30 || return 1
    after="$(docker inspect --format "$format" "$worker")" || return 1
    [ "$before" = "$after" ]
}

# shellcheck disable=SC2317
finish() {
    local status=$?
    release_deploy_lock
    if [ "$status" -ne 0 ] && [ -n "$advice" ]; then
        echo "undo-migration: $advice" >&2
    fi
}

mode="${1:-}"
archive="${2:-}"
case "$mode:$#" in
    :0 | --copy-tag:1 | --yes:1 | --yes:2) ;;
    *) die 'usage: undo-migration.sh [--copy-tag | --yes [release-archive]]' ;;
esac
COMPOSE_DIR=.
advice=""
if [ "$mode" = --yes ]; then
    COMPOSE_DIR="${FERMPLOT_COMPOSE_DIR:-}"
    if [ -z "$COMPOSE_DIR" ] || [ ! -f "$COMPOSE_DIR/docker-compose.base.yml" ] \
        || [ ! -f "$COMPOSE_DIR/docker-compose.prod.yml" ] || [ ! -r "$COMPOSE_DIR/.commit" ]; then
        die "the staged Compose files and commit marker are required. Run the dry run for the Mac command. Nothing was changed."
    fi
    [ -z "$archive" ] || [ -r "$archive" ] || die "cannot read $archive; nothing was changed"
    export FERMPLOT_COMPOSE_DIR="$COMPOSE_DIR"
    if [ -n "${FERMPLOT_DETACHED:-}" ]; then
        take_deploy_lock "$DEPLOY_DIR" undo-migration || exit 1
        trap finish EXIT
    fi
fi

database="$(env_value POSTGRES_DB)"
[[ "$database" =~ ^[a-z_][a-z0-9_]*$ ]] || die "POSTGRES_DB '$database' is not a plain lower-case name"

copy="$(databases_named "${database}_premigration_" | tail -n 1)"
[ -n "$copy" ] || die "there is no copy of $database from before a migration. The other way back is a restore from a backup (docs/ops/deploy-production.md#backups-and-restore); nothing was changed."
note="$(sql "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '$copy'")"
tag="$(sed -n 's/^image_tag=\([^ ]*\) .*/\1/p' <<< "$note")"
from="$(sed -n 's/.* from=\([^ ]*\) .*/\1/p' <<< "$note")"
to="$(sed -n 's/.* to=\([^ ]*\) .*/\1/p' <<< "$note")"
[[ "$tag" =~ ^[A-Za-z0-9._-]+$ ]] || die "$copy does not record the tag it ran; nothing was changed"
if [ "$mode" = --yes ]; then
    staged_commit="$(cat "$COMPOSE_DIR/.commit")"
    if ! [[ "$tag" =~ ^sha-[0-9a-f]{7,40}$ && "$staged_commit" =~ ^[0-9a-f]{40}$ \
        && "$staged_commit" = "${tag#sha-}"* ]]; then
        die "the staged Compose files must be for $tag, the tag recorded by $copy. Nothing was changed."
    fi
fi
stamp="$(sql "SELECT version_num FROM alembic_version" "$database" 2> /dev/null || true)"
[ "$stamp" != "$from" ] || die "$database is at $from, the revision $copy holds, so there is no migration to undo. Deploy $tag again instead; nothing was changed."
# After the migration that the copy is from, each later migration release replaces the
# copy. A copy that is not from the newest migration is one whose replacement failed, and
# it holds the database as it was before releases that ran since.
if [[ "$note" != *" state=pending" && "$stamp" != "$to" ]]; then
    die "$copy is from the migration from $from to $to, and $database is now at ${stamp:-no revision}. The copy is not from the newest migration, so the undo would also remove what later releases wrote; nothing was changed."
fi
# deploy.sh marks the copy when the migration is done. A pending copy at the revision the
# migration went to is from a run that stopped before that mark, now or releases ago.
if [[ "$note" == *" state=pending" && "$stamp" == "$to" ]]; then
    die "$database is at $to, the revision the migration went to, but deploy.sh did not finish that run, so $copy is not marked as the copy of the newest migration. Run ./scripts/ops/deploy.sh first: it marks the copy. Then run the undo; nothing was changed."
fi
if [ "$mode" = --copy-tag ]; then
    printf '%s\n' "$tag"
    exit 0
fi
live_tag="$(env_value IMAGE_TAG)"
failed="${database}_failed_$(date -u +%Y%m%d_%H%M%S)"

if [ "$mode" != --yes ] || [ -z "${FERMPLOT_DETACHED:-}" ]; then
    echo "$copy holds $database at $from, as $tag ran it."
    echo "The undo stops the writers, keeps $database (at ${stamp:-no revision}, with every write since the copy) as ${database}_failed_<time>, puts $copy in its place and starts $tag."
    echo "Results computed after the copy lose their retained inputs; the kept migrated database is for reading rows, not for replay."
fi
if [ "$mode" != --yes ]; then
    echo "Nothing was changed. After Sophie's go, run this on the Mac."
    echo "  scripts/ops/alpha-deploy.sh --undo --allow-migration $tag"
    exit 1
fi
if [ -z "${FERMPLOT_DETACHED:-}" ]; then
    exec "$SCRIPT_DIR/detached.sh" "undo-migration-$(date -u +%Y%m%dT%H%M%SZ)" "$SCRIPT" "$@"
fi

missing="$(missing_images "$tag")"
if [ -n "$missing" ]; then
    IMAGE_TAG="$tag" compose pull
fi

started=$SECONDS
advice="stopped before the rename. The writers may be stopped. Read the lines above before retrying from the Mac or resuming the deploy."
compose stop "${WRITERS[@]}"
running="$(compose ps --status running --services "${WRITERS[@]}")"
[ -z "$running" ] || die "still running: $running"
sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$database', '$copy') AND pid <> pg_backend_pid()" > /dev/null
# One transaction: a stop between the two renames would leave no database under the live name.
sql "ALTER DATABASE $database RENAME TO $failed; ALTER DATABASE $copy RENAME TO $database; COMMENT ON DATABASE $database IS NULL"
after_rename="stopped after the databases were renamed. $database is the copy now. $failed holds the migrated database from $live_tag. Do not run the undo again."
advice="$after_rename Nothing was started. Read the newest box log and ask Sophie before doing anything else."
set_env_value "$FERMPLOT_ENV_FILE" IMAGE_TAG "$tag"

kind="$(FERMPLOT_SKIP_PULL=1 "$SCRIPT_DIR/deploy.sh" --classify | tail -n 1)"
if [ "$kind" != code-only ]; then
    die "$tag classifies as '$kind' against the database that was put back."
fi
recovery=("FERMPLOT_DEPLOY_DIR=$DEPLOY_DIR" "FERMPLOT_COMPOSE_DIR=$COMPOSE_DIR"
    FERMPLOT_APPROVED_DEPLOY_KIND=code-only FERMPLOT_SKIP_PULL=1 "$SCRIPT_DIR/deploy.sh")
if [ -n "$archive" ]; then
    recovery+=(--apply-release "$archive" "$tag" yes)
fi
printf -v recovery_command '%q ' "${recovery[@]}"
advice="$after_rename Before starting the stack, set IMAGE_TAG=$tag in $FERMPLOT_ENV_FILE. Use this command with that tag's staged Compose files.
  $recovery_command"
FERMPLOT_SKIP_PULL=1 FERMPLOT_APPROVED_DEPLOY_KIND=code-only "$SCRIPT_DIR/deploy.sh"
if [ -n "$archive" ]; then
    tar -xf "$archive"
    compose restart nginx
fi
health
worker_healthy || die "worker did not stay running without a restart for the 30 s settle window"

for old in $(databases_named "${database}_failed_"); do
    if [ "$old" != "$failed" ]; then
        sql "DROP DATABASE $old"
        echo "Dropped the older $old"
    fi
done
echo "Put $database back as it was before the migration, on $tag. The migrated database is $failed and $live_tag ran it."
echo "Drop it when it is no longer needed: docker compose --env-file $FERMPLOT_ENV_FILE -f docker-compose.base.yml -f docker-compose.prod.yml exec db psql -U $(env_value POSTGRES_USER) -d postgres -c 'DROP DATABASE $failed'"
echo "Downtime: $((SECONDS - started)) s"
