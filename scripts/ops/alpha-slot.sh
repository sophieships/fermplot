#!/usr/bin/env bash
# Build a second stack (the slot) beside the live one, check it, swap it in, and undo the
# swap (docs/ops/empty-database-bootstrap.md). Run on the box from the deploy directory:
#   alpha-slot.sh prepare <image-tag> | up | swap | rollback | finish --yes | status
# FERMPLOT_NEXT_PORT (default 8081) is the slot's loopback port. FERMPLOT_SUDO (default
# sudo) prefixes every command that touches the root-owned data directories.

set -euo pipefail

DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
NEXT_PORT="${FERMPLOT_NEXT_PORT:-8081}"
SUDO="${FERMPLOT_SUDO-sudo}"
NEXT_PROJECT=fermplot-next
DATA_DIRS=(pgdata storage backend-data corpus)
MARKER=data-generation

die() {
    echo "alpha-slot: $*" >&2
    exit 1
}

cd "$DEPLOY_DIR"
[ -f .env.prod ] || die "no .env.prod in $DEPLOY_DIR"

env_value() {
    awk -F= -v key="$2" '$1 == key { value = substr($0, length(key) + 2) } END { print value }' "$1"
}

LIVE_ROOT="$(env_value .env.prod FERMPLOT_DATA_ROOT)"
[ -n "$LIVE_ROOT" ] || die ".env.prod sets no FERMPLOT_DATA_ROOT"
NEXT_ROOT="$LIVE_ROOT/next"
PREV_ROOT="$LIVE_ROOT/prev"
FAILED_ROOT="$LIVE_ROOT/failed"
LIVE_PORT="$(env_value .env.prod NGINX_HOST_PORT)"
LIVE_PORT="${LIVE_PORT:-8080}"
corpus_root="$(env_value .env.prod FERMPLOT_CORPUS_ROOT)"
if [ -n "$corpus_root" ] && [ "$corpus_root" != "$LIVE_ROOT/corpus" ]; then
    die "FERMPLOT_CORPUS_ROOT=$corpus_root is outside $LIVE_ROOT, so a swap would not move it"
fi

compose() {
    local env_file="$1"
    shift
    FERMPLOT_ENV_FILE="$env_file" docker compose --env-file "$env_file" \
        -f docker-compose.base.yml -f docker-compose.prod.yml "$@"
}

deploy() {
    FERMPLOT_DEPLOY_DIR="$DEPLOY_DIR" FERMPLOT_ENV_FILE="$1" ./scripts/ops/deploy.sh "${@:2}"
}

set_env_value() {
    local file="$1" key="$2" value="$3" rewritten
    rewritten="$(awk -F= -v key="$key" -v value="$value" \
        '$1 == key { if (!done) print key "=" value; done = 1; next } { print } END { if (!done) print key "=" value }' "$file")"
    printf '%s\n' "$rewritten" > "$file"
}

generation_of() {
    if $SUDO test -e "$1/$MARKER"; then
        $SUDO cat "$1/$MARKER"
    else
        echo "1 (unmarked)"
    fi
}

holds_files() {
    [ -n "$($SUDO find "$1" -mindepth 1 ! -type d -print -quit 2>/dev/null)" ]
}

holds_database() {
    $SUDO test -e "$1/pgdata/PG_VERSION"
}

project_containers() {
    docker ps -aq --filter "label=com.docker.compose.project=$1"
}

health() {
    local port="$1" deadline=$((SECONDS + 120)) root me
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

newest_prev() {
    local name
    name="$($SUDO ls -1 "$PREV_ROOT" 2>/dev/null | sort | tail -n 1)"
    [ -n "$name" ] || die "no previous data under $PREV_ROOT"
    [[ "$name" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || die "unexpected entry $PREV_ROOT/$name"
    echo "$name"
}

move_data() {
    local from="$1" to="$2" entry
    $SUDO mkdir -p "$to"
    for entry in "${DATA_DIRS[@]}" "$MARKER"; do
        if $SUDO test -e "$from/$entry"; then
            $SUDO mv "$from/$entry" "$to/$entry"
        fi
    done
}

timestamp() {
    date -u +%Y%m%dT%H%M%SZ
}

prepare() {
    local tag="${1:-}" live_kb free_kb origins generation
    [[ "$tag" =~ ^[A-Za-z0-9._-]+$ ]] || die "usage: alpha-slot.sh prepare <image-tag>"
    [ -z "$(project_containers "$NEXT_PROJECT")" ] || die "the $NEXT_PROJECT stack exists; run swap or remove it first"
    if $SUDO test -e "$NEXT_ROOT" && holds_files "$NEXT_ROOT"; then
        die "$NEXT_ROOT already holds data"
    fi
    holds_database "$LIVE_ROOT" || die "$LIVE_ROOT holds no database"
    live_kb="$($SUDO du -sk "$LIVE_ROOT/pgdata" | awk '{ print $1 }')"
    free_kb="$(df -Pk "$LIVE_ROOT" | awk 'NR == 2 { print $4 }')"
    if [ $((free_kb * 2)) -lt $((live_kb * 3)) ]; then
        die "$((free_kb / 1024)) MB free is under 1.5 times the live database's $((live_kb / 1024)) MB"
    fi

    origins="$(env_value .env.prod ALLOWED_ORIGINS)"
    origins="${origins:-https://alpha.fermplot.com},http://127.0.0.1:$NEXT_PORT,http://localhost:$NEXT_PORT"
    (umask 077 && cp .env.prod .env.next)
    set_env_value .env.next COMPOSE_PROJECT_NAME "$NEXT_PROJECT"
    set_env_value .env.next CONTAINER_PREFIX "$NEXT_PROJECT"
    set_env_value .env.next FERMPLOT_ENV_FILE .env.next
    set_env_value .env.next FERMPLOT_DATA_ROOT "$NEXT_ROOT"
    set_env_value .env.next FERMPLOT_CORPUS_ROOT "$NEXT_ROOT/corpus"
    set_env_value .env.next NGINX_HOST_PORT "$NEXT_PORT"
    set_env_value .env.next CPU_SHARES 256
    set_env_value .env.next IMAGE_TAG "$tag"
    set_env_value .env.next ALLOWED_ORIGINS "$origins"
    set_env_value .env.next RATE_LIMIT_WRITE 600/minute
    set_env_value .env.next EMAIL_BACKEND disabled

    $SUDO mkdir -p "$NEXT_ROOT"/{pgdata,storage/uploads,backend-data,corpus}
    $SUDO chown 999:999 "$NEXT_ROOT/storage" "$NEXT_ROOT/storage/uploads" "$NEXT_ROOT/backend-data"
    $SUDO chown 70:70 "$NEXT_ROOT/pgdata"
    $SUDO chmod 700 "$NEXT_ROOT/pgdata"
    $SUDO chown "$(id -u):$(id -g)" "$NEXT_ROOT/corpus"

    generation="$(deploy .env.next --image-generation | tail -n 1)"
    [[ "$generation" =~ ^[0-9]+$ ]] || die "the image printed '$generation' as its data generation"
    printf '%s\n' "$generation" | $SUDO tee "$NEXT_ROOT/$MARKER" > /dev/null
    echo "Prepared $NEXT_ROOT for $tag at data generation $generation; .env.next written."
}

up() {
    [ -f .env.next ] || die "no .env.next; run prepare first"
    $SUDO test -e "$NEXT_ROOT/$MARKER" || die "$NEXT_ROOT has no $MARKER; run prepare first"
    deploy .env.next
    health "$NEXT_PORT"
}

swap() {
    local stamp live_tag next_tag started
    [ -f .env.next ] || die "no .env.next; run prepare first"
    $SUDO test -e "$NEXT_ROOT/$MARKER" || die "$NEXT_ROOT has no $MARKER"
    holds_database "$NEXT_ROOT" || die "$NEXT_ROOT holds no database; run up first"
    holds_database "$LIVE_ROOT" || die "$LIVE_ROOT holds no database"
    next_tag="$(env_value .env.next IMAGE_TAG)"
    live_tag="$(env_value .env.prod IMAGE_TAG)"
    [ -n "$next_tag" ] && [ -n "$live_tag" ] || die "IMAGE_TAG is blank in .env.next or .env.prod"
    stamp="$(timestamp)"
    $SUDO test ! -e "$PREV_ROOT/$stamp" || die "$PREV_ROOT/$stamp exists"

    started=$SECONDS
    compose .env.next down
    compose .env.prod stop
    trap '[ $? -eq 0 ] || echo "alpha-slot: the swap stopped with the live stack down; run alpha-slot.sh rollback" >&2' EXIT
    move_data "$LIVE_ROOT" "$PREV_ROOT/$stamp"
    printf '%s\n' "$live_tag" | $SUDO tee "$PREV_ROOT/$stamp/image-tag" > /dev/null
    move_data "$NEXT_ROOT" "$LIVE_ROOT"
    $SUDO rmdir "$NEXT_ROOT"
    set_env_value .env.prod IMAGE_TAG "$next_tag"
    deploy .env.prod
    health "$LIVE_PORT"
    trap - EXIT
    echo "Swapped in $next_tag; the previous data and tag $live_tag are in $PREV_ROOT/$stamp."
    echo "Downtime: $((SECONDS - started)) s"
}

rollback() {
    local name stamp tag live_tag started
    name="$(newest_prev)"
    $SUDO test -e "$PREV_ROOT/$name/image-tag" || die "$PREV_ROOT/$name has no image-tag"
    holds_database "$PREV_ROOT/$name" || die "$PREV_ROOT/$name holds no database"
    tag="$($SUDO cat "$PREV_ROOT/$name/image-tag")"
    live_tag="$(env_value .env.prod IMAGE_TAG)"
    stamp="$(timestamp)"
    $SUDO test ! -e "$FAILED_ROOT/$stamp" || die "$FAILED_ROOT/$stamp exists"

    started=$SECONDS
    compose .env.prod stop
    move_data "$LIVE_ROOT" "$FAILED_ROOT/$stamp"
    printf '%s\n' "$live_tag" | $SUDO tee "$FAILED_ROOT/$stamp/image-tag" > /dev/null
    move_data "$PREV_ROOT/$name" "$LIVE_ROOT"
    $SUDO rm "$PREV_ROOT/$name/image-tag"
    $SUDO rmdir "$PREV_ROOT/$name"
    set_env_value .env.prod IMAGE_TAG "$tag"
    deploy .env.prod
    health "$LIVE_PORT"
    echo "Rolled back to $tag; the swapped-in data and tag $live_tag are in $FAILED_ROOT/$stamp."
    echo "Downtime: $((SECONDS - started)) s"
}

finish() {
    local name
    [ "${1:-}" = "--yes" ] || die "finish deletes the newest previous data; pass --yes"
    name="$(newest_prev)"
    health "$LIVE_PORT"
    $SUDO rm -rf -- "${PREV_ROOT:?}/${name:?}"
    echo "Deleted $PREV_ROOT/$name."
}

status() {
    echo "== live ($LIVE_ROOT, generation $(generation_of "$LIVE_ROOT"))"
    compose .env.prod ps
    if [ -f .env.next ]; then
        echo "== next ($NEXT_ROOT, generation $(generation_of "$NEXT_ROOT"))"
        compose .env.next ps
    else
        echo "== next: no .env.next"
    fi
    echo "== previous: $($SUDO ls -1 "$PREV_ROOT" 2>/dev/null | tr '\n' ' ')"
    echo "== failed: $($SUDO ls -1 "$FAILED_ROOT" 2>/dev/null | tr '\n' ' ')"
    df -h "$LIVE_ROOT"
}

command="${1:-}"
shift || true
case "$command" in
    prepare) prepare "$@" ;;
    up) up ;;
    swap) swap ;;
    rollback) rollback ;;
    finish) finish "$@" ;;
    status) status ;;
    *) die "usage: alpha-slot.sh prepare <image-tag> | up | swap | rollback | finish --yes | status" ;;
esac
