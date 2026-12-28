#!/usr/bin/env bash
# Build a second stack (the slot) beside the live one, check it, swap it in, and undo the
# swap (docs/ops/deploy-production.md#slot-rebuilds-and-first-deploy). Run on the box from the deploy directory:
#   alpha-slot.sh prepare <image-tag> | up | swap | rollback | retry
#                 | finish --yes --backup <snapshot-id> | status
# swap and rollback detach from the terminal and log to ~/alpha-slot-<command>-<time>.log,
# so a dropped ssh session does not stop them halfway. They hold the deploy lock
# (deploy-lock.sh) from before live stops until they end. Finish holds the same lock.
# FERMPLOT_NEXT_PORT (default 8081) is the slot's loopback port. FERMPLOT_SUDO (default
# sudo) prefixes every command that touches the root-owned data directories.

set -euo pipefail

# A value exported in the operator's shell would outrank the env files'.
unset COMPOSE_PROJECT_NAME FERMPLOT_DATA_ROOT IMAGE_TAG NGINX_HOST_PORT CONTAINER_PREFIX

SCRIPT="$(readlink -f "$0")"
DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
NEXT_PORT="${FERMPLOT_NEXT_PORT:-8081}"
SUDO="${FERMPLOT_SUDO-sudo}"
SLOT_LOG="$HOME/alpha-slot.log"
NEXT_PROJECT=fermplot-next
MARKER=data-generation
ENTRIES=(pgdata storage backend-data corpus "$MARKER")

die() {
    echo "alpha-slot: $*" >&2
    exit 1
}

# shellcheck source=scripts/ops/deploy-lock.sh
. "$(dirname "$SCRIPT")/deploy-lock.sh"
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
    local files=(-f docker-compose.base.yml -f docker-compose.prod.yml)
    shift
    if [ -n "$(env_value "$env_file" FERMPLOT_LOG_GROUP)" ] && [ -f docker-compose.cloudwatch.yml ]; then
        files+=(-f docker-compose.cloudwatch.yml)
    fi
    FERMPLOT_ENV_FILE="$env_file" docker compose --env-file "$env_file" "${files[@]}" "$@"
}

deploy() {
    FERMPLOT_DEPLOY_DIR="$DEPLOY_DIR" FERMPLOT_ENV_FILE="$1" ./scripts/ops/deploy.sh "${@:2}"
}

set_env_value() {
    local file="$1" key="$2" value="$3" temporary
    temporary="$(umask 077 && mktemp "$file.XXXXXX")"
    awk -F= -v key="$key" -v value="$value" \
        '$1 == key { if (!done) print key "=" value; done = 1; next } { print } END { if (!done) print key "=" value }' \
        "$file" > "$temporary"
    mv -f "$temporary" "$file"
}

check_next_env() {
    [ -f .env.next ] || die "no .env.next; run prepare first"
    [ "$(env_value .env.next COMPOSE_PROJECT_NAME)" = "$NEXT_PROJECT" ] \
        && [ "$(env_value .env.next CONTAINER_PREFIX)" = "$NEXT_PROJECT" ] \
        && [ "$(env_value .env.next FERMPLOT_DATA_ROOT)" = "$NEXT_ROOT" ] \
        || die ".env.next does not name the $NEXT_PROJECT stack in $NEXT_ROOT"
}

generation_of() {
    if $SUDO test -e "$1/$MARKER"; then
        $SUDO cat "$1/$MARKER"
    else
        echo "1 (unmarked)"
    fi
}

running_generation() {
    local output
    if output="$(compose .env.prod exec -T backend python -m app.core.data_generation 2>&1)"; then
        printf '%s\n' "$output" | awk 'NF { line = $1 } END { print line }'
    elif grep -q "No module named app.core.data_generation" <<< "$output"; then
        echo 1
    else
        die "cannot read the running backend's data generation: $output"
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

missing_images() {
    local image
    IMAGE_TAG="$2" compose "$1" config --images | sort -u | while read -r image; do
        docker image inspect "$image" > /dev/null 2>&1 || printf '%s ' "$image"
    done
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

newest_in() {
    local name
    name="$($SUDO ls -1 "$1" 2>/dev/null | sort | tail -n 1)"
    [ -n "$name" ] || die "nothing under $1"
    [[ "$name" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || die "unexpected entry $1/$name"
    echo "$name"
}

move_data() {
    local from="$1" to="$2" entry
    $SUDO mkdir -p "$to"
    for entry in "${ENTRIES[@]}"; do
        if $SUDO test -e "$from/$entry"; then
            $SUDO mv "$from/$entry" "$to/$entry"
        fi
    done
}

timestamp() {
    date -u +%Y%m%dT%H%M%SZ
}

detach() {
    local log status tail_pid
    log="$HOME/alpha-slot-$1-$(timestamp)-$$.log"
    status="$log.exit"
    echo "Running $1 detached; if this session drops, follow it with: tail -f $log"
    # shellcheck disable=SC2016
    ALPHA_SLOT_DETACHED=1 setsid nohup bash -c '"$0" "$1"; echo $? > "$2"' "$SCRIPT" "$1" "$status" \
        > "$log" 2>&1 < /dev/null &
    tail -n +1 -f "$log" &
    tail_pid=$!
    while [ ! -e "$status" ]; do
        sleep 1
    done
    sleep 1
    kill "$tail_pid" 2> /dev/null || true
    exit "$(cat "$status")"
}

prepare() {
    local tag="${1:-}" live_kb free_kb origins generation draft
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

    draft="$(umask 077 && mktemp .env.next.XXXXXX)"
    trap 'rm -f -- "$draft"' EXIT
    cp .env.prod "$draft"
    origins="$(env_value .env.prod ALLOWED_ORIGINS)"
    origins="${origins:-https://alpha.fermplot.com},http://127.0.0.1:$NEXT_PORT,http://localhost:$NEXT_PORT"
    set_env_value "$draft" COMPOSE_PROJECT_NAME "$NEXT_PROJECT"
    set_env_value "$draft" CONTAINER_PREFIX "$NEXT_PROJECT"
    set_env_value "$draft" FERMPLOT_ENV_FILE .env.next
    set_env_value "$draft" FERMPLOT_DATA_ROOT "$NEXT_ROOT"
    set_env_value "$draft" FERMPLOT_CORPUS_ROOT "$NEXT_ROOT/corpus"
    set_env_value "$draft" NGINX_HOST_PORT "$NEXT_PORT"
    set_env_value "$draft" CPU_SHARES 256
    set_env_value "$draft" OOM_SCORE_ADJ 500
    set_env_value "$draft" WORKER_MEM_LIMIT 1g
    set_env_value "$draft" IMAGE_TAG "$tag"
    set_env_value "$draft" ALLOWED_ORIGINS "$origins"
    set_env_value "$draft" RATE_LIMIT_WRITE 600/minute
    set_env_value "$draft" EMAIL_BACKEND disabled

    $SUDO mkdir -p "$NEXT_ROOT"/{pgdata,storage/uploads,backend-data,corpus}
    $SUDO chown 999:999 "$NEXT_ROOT/storage" "$NEXT_ROOT/storage/uploads" "$NEXT_ROOT/backend-data"
    $SUDO chown 70:70 "$NEXT_ROOT/pgdata"
    $SUDO chmod 700 "$NEXT_ROOT/pgdata"
    $SUDO chown "$(id -u):$(id -g)" "$NEXT_ROOT/corpus"

    generation="$(deploy "$draft" --image-generation | tail -n 1)"
    [[ "$generation" =~ ^[0-9]+$ ]] || die "the image printed '$generation' as its data generation"
    printf '%s\n' "$generation" | $SUDO tee "$NEXT_ROOT/$MARKER" > /dev/null
    mv -f "$draft" .env.next
    trap - EXIT
    echo "Prepared $NEXT_ROOT for $tag at data generation $generation; .env.next written."
}

up() {
    check_next_env
    $SUDO test -e "$NEXT_ROOT/$MARKER" || die "$NEXT_ROOT has no $MARKER; run prepare first"
    deploy .env.next
    health "$NEXT_PORT"
}

swap() {
    local stamp live_tag live_images next_tag started missing prev
    check_next_env
    $SUDO test -e "$NEXT_ROOT/$MARKER" || die "$NEXT_ROOT has no $MARKER"
    holds_database "$NEXT_ROOT" || die "$NEXT_ROOT holds no database; run up first"
    holds_database "$LIVE_ROOT" || die "$LIVE_ROOT holds no database"
    next_tag="$(env_value .env.next IMAGE_TAG)"
    live_tag="$(env_value .env.prod IMAGE_TAG)"
    [ -n "$next_tag" ] && [ -n "$live_tag" ] || die "IMAGE_TAG is blank in .env.next or .env.prod"
    missing="$(missing_images .env.next "$next_tag")$(missing_images .env.prod "$live_tag")"
    [ -z "$missing" ] || die "not on the box, so a swap or rollback would pull while live is down: $missing"
    live_images="$(deploy .env.prod --image-digests "$live_tag")" \
        || die "cannot read the registry digests of $live_tag, so a rollback could not start that exact build"
    stamp="$(timestamp)"
    prev="$PREV_ROOT/$stamp"
    $SUDO test ! -e "$prev" || die "$prev exists"

    if ! $SUDO test -e "$LIVE_ROOT/$MARKER"; then
        echo 1 | $SUDO tee "$LIVE_ROOT/$MARKER" > /dev/null
    fi
    $SUDO mkdir -p "$prev"
    printf '%s\n' "$live_tag" | $SUDO tee "$prev/image-tag" > /dev/null
    printf '%s\n' "$live_images" | $SUDO tee "$prev/image-digests" > /dev/null

    started=$SECONDS
    advice="the swap stopped before it finished; run alpha-slot.sh rollback"
    compose .env.next down
    compose .env.prod stop
    move_data "$LIVE_ROOT" "$prev"
    move_data "$NEXT_ROOT" "$LIVE_ROOT"
    $SUDO rmdir "$NEXT_ROOT"
    set_env_value .env.prod IMAGE_TAG "$next_tag"
    FERMPLOT_SKIP_PULL=1 deploy .env.prod
    health "$LIVE_PORT"
    advice=""
    echo "Swapped in $next_tag; the previous data, tag $live_tag and its digests $live_images are in $prev."
    echo "Downtime: $((SECONDS - started)) s"
}

rollback() {
    local name prev tag images image live_tag failed="" started missing entry
    name="$(newest_in "$PREV_ROOT")"
    prev="$PREV_ROOT/$name"
    $SUDO test -e "$prev/image-tag" || die "$prev has no image-tag"
    holds_database "$prev" || holds_database "$LIVE_ROOT" || die "neither $prev nor $LIVE_ROOT holds a database"
    tag="$($SUDO cat "$prev/image-tag")"
    images=""
    if $SUDO test -e "$prev/image-digests"; then
        images="$($SUDO cat "$prev/image-digests")"
    else
        echo "$prev records no image digests; the rollback starts $tag by its tag."
    fi
    live_tag="$(env_value .env.prod IMAGE_TAG)"
    missing="$(missing_images .env.prod "$tag")"
    for image in ${images//,/ }; do
        docker image inspect "$image" > /dev/null 2>&1 || missing+="$image "
    done
    [ -z "$missing" ] || die "not on the box, and a rollback does not pull while live is down: $missing"
    for entry in "${ENTRIES[@]}"; do
        if $SUDO test -e "$prev/$entry" && $SUDO test -e "$LIVE_ROOT/$entry"; then
            failed="$FAILED_ROOT/$(timestamp)"
            $SUDO test ! -e "$failed" || die "$failed exists"
            break
        fi
    done

    started=$SECONDS
    advice="the rollback stopped before it finished. After fixing the error above, run alpha-slot.sh rollback again."
    compose .env.prod stop
    if [ -n "$failed" ]; then
        $SUDO mkdir -p "$failed"
        printf '%s\n' "$live_tag" | $SUDO tee "$failed/image-tag" > /dev/null
    fi
    for entry in "${ENTRIES[@]}"; do
        $SUDO test -e "$prev/$entry" || continue
        if $SUDO test -e "$LIVE_ROOT/$entry"; then
            $SUDO mv "$LIVE_ROOT/$entry" "${failed:?}/$entry"
        fi
        $SUDO mv "$prev/$entry" "$LIVE_ROOT/$entry"
    done
    set_env_value .env.prod IMAGE_TAG "$tag"
    FERMPLOT_SKIP_PULL=1 FERMPLOT_IMAGE_DIGESTS="$images" deploy .env.prod
    health "$LIVE_PORT"
    $SUDO rm -f "${prev:?}/image-digests" "${prev:?}/image-tag"
    $SUDO rmdir "${prev:?}"
    advice=""
    if [ -n "$failed" ]; then
        echo "Rolled back to $tag; the swapped-in data and tag $live_tag are in $failed."
    else
        echo "Rolled back to $tag."
    fi
    echo "Downtime: $((SECONDS - started)) s"
}

retry() {
    local name failed tag
    check_next_env
    [ -z "$(project_containers "$NEXT_PROJECT")" ] || die "the $NEXT_PROJECT stack exists"
    if $SUDO test -e "$NEXT_ROOT" && holds_files "$NEXT_ROOT"; then
        die "$NEXT_ROOT already holds data"
    fi
    name="$(newest_in "$FAILED_ROOT")"
    failed="$FAILED_ROOT/$name"
    holds_database "$failed" || die "$failed holds no database"
    tag="$($SUDO cat "$failed/image-tag")"
    [ "$tag" = "$(env_value .env.next IMAGE_TAG)" ] || die "$failed holds $tag, but .env.next names $(env_value .env.next IMAGE_TAG)"
    move_data "$failed" "$NEXT_ROOT"
    $SUDO rm "$failed/image-tag"
    $SUDO rmdir "$failed"
    echo "Moved $failed back to $NEXT_ROOT; run up to check it again, then swap."
}

finish() {
    local name marker running yes="" backup=""
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --yes) yes=1 ;;
            --backup) [ "$#" -gt 1 ] || break; backup="$2"; shift ;;
            *) die "usage: alpha-slot.sh finish --yes --backup <snapshot-id>" ;;
        esac
        shift
    done
    [ -n "$yes" ] || die "finish deletes the newest previous data; pass --yes"
    [[ "$backup" =~ ^[A-Za-z0-9._:/-]+$ ]] \
        || die "finish deletes the newest previous data; pass --backup <snapshot-id>"
    name="$(newest_in "$PREV_ROOT")"
    holds_database "$LIVE_ROOT" || die "$LIVE_ROOT holds no database"
    marker="$($SUDO cat "$LIVE_ROOT/$MARKER" 2>/dev/null || echo missing)"
    running="$(running_generation)"
    [ "$marker" = "$running" ] || die "$LIVE_ROOT/$MARKER says $marker, but the running backend reads generation $running"
    health "$LIVE_PORT"
    echo "$(timestamp) finish: deleting $PREV_ROOT/$name; backup $backup" >> "$SLOT_LOG"
    $SUDO rm -rf -- "${PREV_ROOT:?}/${name:?}"
    rm -f -- .env.next
    echo "Deleted $PREV_ROOT/$name and .env.next; backup $backup is recorded in $SLOT_LOG."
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

advice=""
leave() {
    local status=$?
    release_deploy_lock
    if [ "$status" -ne 0 ] && [ -n "$advice" ]; then
        echo "alpha-slot: $advice" >&2
    fi
}

command="${1:-}"
shift || true
case "$command" in
    swap | rollback)
        [ -n "${ALPHA_SLOT_DETACHED:-}" ] || detach "$command"
        ;;
esac
case "$command" in
    swap | rollback | finish)
        take_deploy_lock "$DEPLOY_DIR" alpha-slot || exit 1
        trap leave EXIT
        "$command" "$@"
        ;;
    prepare) prepare "$@" ;;
    up) up ;;
    retry) retry ;;
    status) status ;;
    *) die "usage: alpha-slot.sh prepare <image-tag> | up | swap | rollback | retry | finish --yes --backup <snapshot-id> | status" ;;
esac
