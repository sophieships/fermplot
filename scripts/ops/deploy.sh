#!/usr/bin/env bash
# Routine deploy on the box (docs/ops/deploy-production.md (g)): pull IMAGE_TAG from
# the env file (FERMPLOT_ENV_FILE, default .env.prod) and start it. A release whose data
# generation differs from the data root's is refused before anything stops
# (docs/ops/empty-database-bootstrap.md). When the image's Alembic head differs from the
# database's stamp, every writer is stopped first and the migration runs once from a
# one-off container (docs/ops/scientific-workbench-rollout.md, "Drained maintenance window").
# Before that migration the database is copied, so scripts/ops/undo-migration.sh can put it
# back. A rerun after a failure at any step resumes from the database's stamp.
# `deploy.sh --image-generation` pulls and prints the release's generation, changing nothing.
# `deploy.sh --classify [image-tag]` pulls the backend image and prints the kind of that tag
# (default: the env file's), changing nothing: code-only, migration, rebuild, or behind when
# the image does not know the revision the database is at.
# `deploy.sh --image-digests [image-tag]` prints the registry digest (repo@sha256:...) of each
# image of that tag (default: the env file's) on the box, comma-separated, changing nothing.
# FERMPLOT_SKIP_PULL=1 skips the pull, for a deploy whose images are already on the box.
# FERMPLOT_IMAGE_DIGESTS=<repo@sha256:...>[,...] deploys exactly those builds of IMAGE_TAG:
# each must be on the box, the tag is pointed at it, and nothing is pulled.

set -euo pipefail

# A value exported in the operator's shell would outrank the env file's.
unset COMPOSE_PROJECT_NAME FERMPLOT_DATA_ROOT IMAGE_TAG NGINX_HOST_PORT CONTAINER_PREFIX

DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
COMPOSE_DIR="${FERMPLOT_COMPOSE_DIR:-.}"
export FERMPLOT_ENV_FILE="${FERMPLOT_ENV_FILE:-.env.prod}"
WRITERS=(backend worker)

mode="${1:-}"
release_archive=""
restart_nginx=no
approved_kind="${FERMPLOT_APPROVED_DEPLOY_KIND:-}"
case "$approved_kind" in
    "" | code-only | migration) ;;
    *) echo "deploy.sh: approved deploy kind must be code-only or migration" >&2; exit 1 ;;
esac
case "$mode" in
    "" | --image-generation) ;;
    --apply-release)
        if [ "$#" -ne 4 ] || ! [[ "$3" =~ ^[A-Za-z0-9._-]+$ && "$4" =~ ^(yes|no)$ ]]; then
            echo "usage: deploy.sh --apply-release <archive> <image-tag> <restart-nginx: yes|no>" >&2
            exit 1
        fi
        release_archive="$2"
        release_tag="$3"
        restart_nginx="$4"
        mode=""
        ;;
    --classify | --image-digests)
        if [ -n "${2:-}" ]; then
            if ! [[ "$2" =~ ^[A-Za-z0-9._-]+$ ]]; then
                echo "deploy.sh: '$2' is not an image tag" >&2
                exit 1
            fi
            export IMAGE_TAG="$2"
        fi
        ;;
    *)
        echo "usage: deploy.sh [--image-generation | --classify [image-tag] | --image-digests [image-tag]]" >&2
        exit 1
        ;;
esac

SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
# shellcheck source=scripts/ops/deploy-lock.sh
. "$SCRIPT_DIR/deploy-lock.sh"
# shellcheck source=scripts/ops/stale-images.sh
. "$SCRIPT_DIR/stale-images.sh"
cd "$DEPLOY_DIR"

compose() {
    local files=(-f "$COMPOSE_DIR/docker-compose.base.yml" -f "$COMPOSE_DIR/docker-compose.prod.yml")
    # A release from before the file existed keeps Docker's local log.
    if [ -n "$(env_value FERMPLOT_LOG_GROUP)" ] && [ -f "$COMPOSE_DIR/docker-compose.cloudwatch.yml" ]; then
        files+=(-f "$COMPOSE_DIR/docker-compose.cloudwatch.yml")
    fi
    docker compose --project-directory "$PWD" --env-file "$FERMPLOT_ENV_FILE" "${files[@]}" "$@"
}

# The image entrypoint would migrate and seed. Compose can also recreate db during a probe.
alembic() {
    local no_deps=""
    if [ "$mode" = --classify ] || [ "$approved_kind" = code-only ]; then
        no_deps=--no-deps
    fi
    compose run --rm -T ${no_deps:+"$no_deps"} --entrypoint python backend -m alembic "$@"
}

revision() {
    alembic "$@" | awk 'NF { revision = $1 } END { print revision }'
}

# Images published before app.core.data_generation existed read generation 1.
image_generation() {
    local errors output
    errors="$(mktemp)"
    if output="$(compose run --rm -T --no-deps --entrypoint python backend -m app.core.data_generation 2>"$errors")"; then
        rm -f "$errors"
        output="$(printf '%s\n' "$output" | awk 'NF { line = $1 } END { print line }')"
    elif grep -q "No module named app.core.data_generation" "$errors"; then
        rm -f "$errors"
        output=1
    else
        cat "$errors" >&2
        rm -f "$errors"
        return 1
    fi
    if ! [[ "$output" =~ ^[0-9]+$ ]]; then
        echo "The image printed '$output' as its data generation." >&2
        return 1
    fi
    echo "$output"
}

data_root() {
    local root
    root="$(env_value FERMPLOT_DATA_ROOT)"
    echo "${root:-/srv/fermplot}"
}

host_generation() {
    local marker
    marker="$(data_root)/data-generation"
    if [ ! -e "$marker" ]; then
        echo 1
        return
    fi
    tr -d '[:space:]' < "$marker"
}

sql() {
    compose exec -T db psql -U "$(env_value POSTGRES_USER)" -d postgres -v ON_ERROR_STOP=1 -XAtq -c "$1"
}

copies() {
    sql "SELECT datname FROM pg_database WHERE starts_with(datname, '${database}_premigration_') ORDER BY datname"
}

copy_note() {
    sql "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '$1'"
}

# A copy whose migration stopped partway is the only clean one from before it. A
# pending copy of a migration that reached its revision is not one: the run stopped
# after the migration, and the copy is from before a migration that is done.
unfinished() {
    [[ "$1" == *" state=pending" && "$1" != *" from=$current "* && "$1" != *" to=$current "* ]]
}

container() {
    local prefix
    prefix="$(env_value CONTAINER_PREFIX "${2:-$FERMPLOT_ENV_FILE}")"
    echo "${prefix:-fermplot}-$1"
}

running_tag() {
    local image
    image="$(docker inspect --format '{{.Config.Image}}' "$(container backend "${1:-$FERMPLOT_ENV_FILE}")" 2> /dev/null || true)"
    echo "${image##*:}"
}

# postgres and nginx are not tagged by IMAGE_TAG and do not change with a release.
release_images() {
    local image
    for image in $(compose config --images); do
        if [ -n "${IMAGE_TAG:-}" ] && [[ "$image" == *":$IMAGE_TAG" ]]; then
            echo "$image"
        fi
    done | sort -u
}

# Prints the first line on stdin that is a registry digest of the image $1.
digest_of() {
    awk -v prefix="${1%:*}@sha256:" 'index($0, prefix) == 1 { print; exit }'
}

image_digests() {
    local image digest digests=""
    for image in $(release_images); do
        digest="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$image" 2> /dev/null | digest_of "$image")" || true
        if [ -z "$digest" ]; then
            echo "$image has no registry digest on this box: it is not here, or it was not pulled from a registry." >&2
            return 1
        fi
        digests="${digests:+$digests,}$digest"
    done
    if [ -z "$digests" ]; then
        echo "IMAGE_TAG '${IMAGE_TAG:-}' names no image of this release." >&2
        return 1
    fi
    echo "$digests"
}

refuse_a_pull_that_will_not_fit() {
    local images live_tag="" id bytes docker_root free_kb
    local ids=()
    images="$(fermplot_images)"
    [ -n "$images" ] || return 0
    if [ -f .env.prod ]; then
        live_tag="$(running_tag .env.prod)"
        live_tag="${live_tag:-$(env_value IMAGE_TAG .env.prod)}"
    fi
    images="$(awk -v tag="$live_tag" -v services="$*" '
        {
            service = $1
            sub(/^.*[\/-]/, "", service)
            if (services != "" && !index(" " services " ", " " service " ")) next
            if (!(service in newest)) newest[service] = $3
            if (tag != "" && $2 == tag && !(service in live)) live[service] = $3
        }
        END {
            for (service in newest) print (service in live) ? live[service] : newest[service]
        }
    ' <<< "$images" | sort -u)"
    [ -n "$images" ] || return 0
    while read -r id; do ids+=("$id"); done <<< "$images"
    bytes="$(docker image inspect --format '{{.Size}}' "${ids[@]}" | awk '{ total += $1 } END { printf "%.0f\n", total }')"
    docker_root="$(docker info --format '{{.DockerRootDir}}')"
    free_kb="$(df -Pk "$docker_root" | awk 'NR == 2 { print $4 }')"
    if [ $((free_kb * 1024)) -lt "$bytes" ]; then
        echo "Refusing to deploy: $((free_kb / 1024)) MB free in $docker_root is under the $(((bytes + 1048575) / 1048576)) MB needed for the image pull; nothing was stopped." >&2
        exit 1
    fi
}

pin_images() {
    local image images ref repository pins=""
    local pulls=() services=()
    images="$(release_images)"
    if [ -z "$images" ]; then
        echo "Refusing to deploy: IMAGE_TAG '${IMAGE_TAG:-}' names no image of this release; nothing was stopped." >&2
        exit 1
    fi
    for image in $images; do
        ref="$(tr , '\n' <<< "$FERMPLOT_IMAGE_DIGESTS" | digest_of "$image")"
        if [ -z "$ref" ]; then
            echo "Refusing to deploy: FERMPLOT_IMAGE_DIGESTS names no digest of $image; nothing was stopped." >&2
            exit 1
        fi
        if ! docker image inspect "$ref" > /dev/null 2>&1; then
            if [ "$mode" != --classify ] || [ "${FERMPLOT_SKIP_PULL:-}" = 1 ]; then
                echo "Refusing to deploy: $ref is not on the box; nothing was stopped." >&2
                exit 1
            fi
            repository="${ref%@*}"
            pulls+=("$ref")
            services+=("${repository##*[/-]}")
        fi
        pins+="$ref $image"$'\n'
    done
    if [ -n "${pulls[0]:-}" ]; then
        refuse_a_pull_that_will_not_fit "${services[@]}"
        for ref in "${pulls[@]}"; do docker pull "$ref"; done
    fi
    while read -r ref image; do
        docker tag "$ref" "$image"
        echo "Pointed $image at $ref"
    done <<< "${pins%$'\n'}"
}

refuse_a_copy_that_will_not_fit() {
    local size free_kb
    size="$(sql "SELECT pg_database_size('$database')")"
    free_kb="$(df -Pk "$(data_root)" | awk 'NR == 2 { print $4 }')"
    if [ $((free_kb * 1024 * 2)) -lt $((size * 3)) ]; then
        echo "Refusing to migrate: $((free_kb / 1024)) MB free in $(data_root) is under 1.5 times the database's $((size / 1024 / 1024)) MB, so the copy taken before the migration may not fit; nothing was stopped." >&2
        exit 1
    fi
}

take_copy() {
    local ended old started=$SECONDS
    copy="${database}_premigration_$(date -u +%Y%m%d_%H%M%S)"
    note="image_tag=$previous_tag from=$current to=$head state=pending"
    # The copy needs the database to itself. With the writers stopped, a session still
    # here is a backup, a probe or an operator command: each can run again, and waiting
    # for one keeps the site down. pg_terminate_backend is in the select list because the
    # planner may run a WHERE condition before the ones that pick the sessions.
    ended="$(sql "SELECT CASE WHEN pg_terminate_backend(pid) THEN concat_ws(' ', usename, application_name, state) END FROM pg_stat_activity WHERE datname = '$database' AND pid <> pg_backend_pid()")"
    if [ -n "$ended" ]; then
        echo "Ended the sessions left on $database:"
        echo "$ended"
    fi
    sql "CREATE DATABASE $copy TEMPLATE $database STRATEGY FILE_COPY"
    sql "COMMENT ON DATABASE $copy IS '$note'"
    echo "Copied $database to $copy in $((SECONDS - started)) s"
    for old in $(copies); do
        if [ "$old" = "$copy" ]; then
            continue
        fi
        if unfinished "$(copy_note "$old")"; then
            echo "Keeping the older copy $old: the migration it was taken for did not finish."
        else
            sql "DROP DATABASE $old"
            echo "Dropped the older copy $old"
        fi
    done
}

# New connections to the database wait for the whole copy, so the db health check can fail
# until Docker marks the container unhealthy. compose run then fails at once on that
# dependency instead of waiting for its next probe.
wait_for_healthy_db() {
    local attempt name status started=$SECONDS
    name="$(container db)"
    for attempt in {1..30}; do
        status="$(docker inspect --format '{{.State.Health.Status}}' "$name" 2> /dev/null || true)"
        if [ "$status" = healthy ]; then
            return 0
        fi
        if [ "$attempt" = 1 ]; then
            echo "Waiting for $name to report healthy after the copy; it reports '$status'."
        fi
        if [ "$attempt" -lt 30 ]; then
            sleep 2
        fi
    done
    echo "Refusing to migrate: $name still reports '$status' $((SECONDS - started)) s after the copy, and the migration cannot start without a healthy db. The writers stay stopped and nothing was migrated; $copy stays state=pending. When $name is healthy, run deploy.sh again, or deploy $previous_tag, which needs no migration." >&2
    exit 1
}

if [ -z "$mode" ]; then
    if ! take_deploy_lock "$DEPLOY_DIR" deploy.sh; then
        [ -z "$release_archive" ] && exit 1
        exit 73
    fi
    trap release_deploy_lock EXIT
fi

if [ -n "$release_archive" ]; then
    tar -xf "$release_archive"
    draft="$(umask 077 && mktemp "$FERMPLOT_ENV_FILE.XXXXXX")"
    sed "s/^IMAGE_TAG=.*/IMAGE_TAG=$release_tag/" "$FERMPLOT_ENV_FILE" > "$draft"
    mv -f "$draft" "$FERMPLOT_ENV_FILE"
fi

# One run deploys one tag, also when the env file changes while it runs.
if [ -z "${IMAGE_TAG:-}" ]; then
    IMAGE_TAG="$(env_value IMAGE_TAG)"
    if [ -n "$IMAGE_TAG" ]; then
        export IMAGE_TAG
    else
        unset IMAGE_TAG
    fi
fi
if [ "$mode" = --image-digests ]; then
    image_digests
    exit 0
fi
if { [ -z "$mode" ] || [ "$mode" = --classify ]; } && [ -n "${FERMPLOT_IMAGE_DIGESTS:-}" ]; then
    pin_images
elif [ "${FERMPLOT_SKIP_PULL:-}" = 1 ]; then
    :
elif [ "$mode" = "--classify" ]; then
    # A pull of every service could bring a newer postgres or nginx image, and the next
    # compose command would then recreate that container.
    refuse_a_pull_that_will_not_fit backend
    compose pull backend
else
    refuse_a_pull_that_will_not_fit
    compose pull
fi
release_generation="$(image_generation)"
if [ "$mode" = "--image-generation" ]; then
    echo "$release_generation"
    exit 0
fi
data_generation="$(host_generation)"
if [ "$mode" = "--classify" ]; then
    if [ "$release_generation" != "$data_generation" ]; then
        echo rebuild
        exit 0
    fi
    head="$(revision heads)"
    errors="$(mktemp)"
    if current="$(revision current 2> "$errors")"; then
        rm -f "$errors"
    elif grep -q -e "revision this checkout does not know" -e "Can't locate revision" "$errors"; then
        rm -f "$errors"
        echo behind
        exit 0
    else
        cat "$errors" >&2
        rm -f "$errors"
        exit 1
    fi
    if [ "$head" = "$current" ]; then
        echo code-only
    else
        echo migration
    fi
    exit 0
fi
echo "Image data generation: $release_generation; data root: $data_generation"
if [ "$release_generation" != "$data_generation" ]; then
    echo "Refusing to deploy: the image reads data generation $release_generation and the data root holds generation $data_generation. Rebuild through a slot (docs/ops/empty-database-bootstrap.md); nothing was stopped." >&2
    exit 1
fi

head="$(revision heads)"
current="$(revision current)"
echo "Image head: $head; alembic current: ${current:-none}"

if [ "$head" != "$current" ]; then
    if [ "$approved_kind" = code-only ]; then
        echo "Refusing to migrate: ${IMAGE_TAG:-this image} was approved as code-only. Nothing was stopped. Run alpha-deploy.sh --allow-migration ${IMAGE_TAG:-<image-tag>} after the migration is approved." >&2
        exit 1
    fi
    copy=""
    if [ -n "$current" ]; then
        database="$(env_value POSTGRES_DB)"
        if ! [[ "$database" =~ ^[a-z_][a-z0-9_]*$ && "$head$current" =~ ^[A-Za-z0-9_]+$ ]]; then
            echo "Refusing to migrate: database '$database' or revision '$head' or '$current' is not a plain name; nothing was stopped." >&2
            exit 1
        fi
        copy="$(copies | tail -n 1)"
        note=""
        if [ -n "$copy" ]; then
            note="$(copy_note "$copy")"
        fi
        # A copy taken now would hold a half-migrated database. The release that finishes
        # the migration can be another one than the release that started it.
        if unfinished "$note"; then
            echo "Keeping $copy, the copy from before a migration that stopped partway."
            # A run that stops after this migration must find the revision it went to.
            note="${note% to=*} to=$head state=pending"
            sql "COMMENT ON DATABASE $copy IS '$note'"
        else
            copy=""
            previous_tag="$(running_tag)"
            if ! [[ "$previous_tag" =~ ^[A-Za-z0-9._-]+$ ]]; then
                echo "Refusing to migrate: no backend container names the tag an undo would go back to. Start the previous release first; nothing was stopped." >&2
                exit 1
            fi
            refuse_a_copy_that_will_not_fit
        fi
    fi
    echo "Draining writers: ${WRITERS[*]}"
    compose stop "${WRITERS[@]}"
    # A service this release dropped from the compose files is a writer the list cannot name.
    compose up --no-start --no-recreate --remove-orphans
    running="$(compose ps --status running --services "${WRITERS[@]}")"
    if [ -n "$running" ]; then
        echo "Refusing to migrate while running: $running" >&2
        exit 1
    fi
    if [ -n "$current" ] && [ -z "$copy" ]; then
        take_copy
        wait_for_healthy_db
    fi
    alembic upgrade head
    current="$(revision current)"
    echo "alembic current: $current"
    if [ "$current" != "$head" ]; then
        echo "alembic current $current is not the image head $head; writers stay stopped." >&2
        exit 1
    fi
    if [ -n "$copy" ]; then
        sql "COMMENT ON DATABASE $copy IS '${note% state=*} state=migrated'"
    fi
elif [ -n "$current" ]; then
    database="$(env_value POSTGRES_DB)"
    if [[ "$database" =~ ^[a-z_][a-z0-9_]*$ ]]; then
        copy="$(copies | tail -n 1)"
        if [ -n "$copy" ]; then
            note="$(copy_note "$copy")"
            if [[ "$note" == *" to=$current state=pending" ]]; then
                sql "COMMENT ON DATABASE $copy IS '${note% state=*} state=migrated'"
                echo "Marked $copy migrated: an earlier run stopped after its migration reached $current."
            fi
        fi
    fi
fi

# --remove-orphans: a service dropped from the compose files would otherwise keep running.
compose up -d --wait --remove-orphans
if [ "$restart_nginx" = yes ]; then
    compose restart nginx
fi
if stale_images="$(FERMPLOT_DEPLOY_DIR="$PWD" "$SCRIPT_DIR/stale-images.sh")"; then
    while read -r image; do
        if [ -n "$image" ] && ! docker image rm --no-prune "$image"; then
            echo "deploy.sh: could not remove stale image $image." >&2
        fi
    done <<< "$stale_images"
else
    echo "deploy.sh: could not select stale images for cleanup." >&2
fi
