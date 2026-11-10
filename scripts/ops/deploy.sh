#!/usr/bin/env bash
# Routine deploy on the box (docs/ops/deploy-production.md (g)): pull IMAGE_TAG from
# .env.prod and start it. When the image's Alembic head differs from the database's
# stamp, every writer is stopped first and the migration runs once from a one-off
# container (docs/ops/scientific-workbench-rollout.md, "Drained maintenance window").
# A rerun after a failure at any step resumes from the database's stamp.

set -euo pipefail

DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
WRITERS=(backend worker)

cd "$DEPLOY_DIR"

compose() {
    docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml "$@"
}

# The image entrypoint would migrate and seed; these runs must only read or migrate.
alembic() {
    compose run --rm -T --entrypoint python backend -m alembic "$@"
}

revision() {
    alembic "$@" | awk 'NF { revision = $1 } END { print revision }'
}

compose pull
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
