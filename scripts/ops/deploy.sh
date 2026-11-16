#!/usr/bin/env bash
# Routine deploy on the box (docs/ops/deploy-production.md (g)): pull IMAGE_TAG from
# the env file (FERMPLOT_ENV_FILE, default .env.prod) and start it. A release whose data
# generation differs from the data root's is refused before anything stops
# (docs/ops/empty-database-bootstrap.md). When the image's Alembic head differs from the
# database's stamp, every writer is stopped first and the migration runs once from a
# one-off container (docs/ops/scientific-workbench-rollout.md, "Drained maintenance window").
# A rerun after a failure at any step resumes from the database's stamp.
# `deploy.sh --image-generation` pulls and prints the release's generation, changing nothing.
# FERMPLOT_SKIP_PULL=1 skips the pull, for a deploy whose images are already on the box.

set -euo pipefail

# A value exported in the operator's shell would outrank the env file's.
unset COMPOSE_PROJECT_NAME FERMPLOT_DATA_ROOT IMAGE_TAG NGINX_HOST_PORT CONTAINER_PREFIX

DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
export FERMPLOT_ENV_FILE="${FERMPLOT_ENV_FILE:-.env.prod}"
WRITERS=(backend worker)

cd "$DEPLOY_DIR"

compose() {
    docker compose --env-file "$FERMPLOT_ENV_FILE" -f docker-compose.base.yml -f docker-compose.prod.yml "$@"
}

env_value() {
    awk -F= -v key="$1" '$1 == key { value = substr($0, length(key) + 2) } END { print value }' "$FERMPLOT_ENV_FILE"
}

# The image entrypoint would migrate and seed; these runs must only read or migrate.
alembic() {
    compose run --rm -T --entrypoint python backend -m alembic "$@"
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

host_generation() {
    local marker
    marker="$(env_value FERMPLOT_DATA_ROOT)"
    marker="${marker:-/srv/fermplot}/data-generation"
    if [ ! -e "$marker" ]; then
        echo 1
        return
    fi
    tr -d '[:space:]' < "$marker"
}

if [ "${FERMPLOT_SKIP_PULL:-}" != 1 ]; then
    compose pull
fi
release_generation="$(image_generation)"
if [ "${1:-}" = "--image-generation" ]; then
    echo "$release_generation"
    exit 0
fi
data_generation="$(host_generation)"
echo "Image data generation: $release_generation; data root: $data_generation"
if [ "$release_generation" != "$data_generation" ]; then
    echo "Refusing to deploy: the image reads data generation $release_generation and the data root holds generation $data_generation. Rebuild through a slot (docs/ops/empty-database-bootstrap.md); nothing was stopped." >&2
    exit 1
fi

head="$(revision heads)"
current="$(revision current)"
echo "Image head: $head; alembic current: ${current:-none}"

if [ "$head" != "$current" ]; then
    echo "Draining writers: ${WRITERS[*]}"
    compose stop "${WRITERS[@]}"
    # A service this release dropped from the compose files is a writer the list cannot name.
    compose up --no-start --no-recreate --remove-orphans
    running="$(compose ps --status running --services "${WRITERS[@]}")"
    if [ -n "$running" ]; then
        echo "Refusing to migrate while running: $running" >&2
        exit 1
    fi
    alembic upgrade head
    current="$(revision current)"
    echo "alembic current: $current"
    if [ "$current" != "$head" ]; then
        echo "alembic current $current is not the image head $head; writers stay stopped." >&2
        exit 1
    fi
fi

# --remove-orphans: a service dropped from the compose files would otherwise keep running.
compose up -d --remove-orphans
