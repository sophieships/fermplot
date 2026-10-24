#!/usr/bin/env bash
# Recreate each upstream of the compose nginx on a new address and check nginx follows it
# without a restart (#1408). Runs the production nginx service and template against stub
# upstreams on Docker Desktop; touches no other container. Rerunnable: it removes what it
# started, by name, before and after.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE_FILE="$ROOT/scripts/ops/nginx-reresolve-rehearsal.yml"
URL="http://127.0.0.1:18080"
NGINX=fermplot-rehearsal-nginx
SQUATTER=fermplot-rehearsal-squatter

log() {
    printf '==> %s\n' "$*"
}

# The extended production file interpolates these; empty values keep compose from warning.
compose() {
    DATABASE_URL='' POSTGRES_DB='' POSTGRES_USER='' POSTGRES_PASSWORD='' \
        docker compose -f "$COMPOSE_FILE" "$@"
}

cleanup() {
    docker rm -f fermplot-rehearsal-nginx fermplot-rehearsal-backend \
        fermplot-rehearsal-frontend fermplot-rehearsal-squatter >/dev/null 2>&1 || true
    docker network rm fermplot-rehearsal-backend-net fermplot-rehearsal-frontend-net \
        >/dev/null 2>&1 || true
}
trap cleanup EXIT

address() {
    docker inspect --format "{{(index .NetworkSettings.Networks \"$2\").IPAddress}}" "$1"
}

wait_for() {
    local path=$1 want=$2 code=""
    for _ in $(seq 1 30); do
        code="$(curl -s -o /dev/null -w '%{http_code}' "$URL$path" || true)"
        [ "$code" = "$want" ] && return 0
        sleep 1
    done
    echo "FAIL: $URL$path answered $code after 30 s, wanted $want" >&2
    return 1
}

rehearse() {
    local service=$1 network=$2 path=$3 want=$4
    local container="fermplot-rehearsal-$service" old new

    old="$(address "$container" "$network")"
    log "$service is at $old; removing it and pinning a squatter to that address"
    compose rm -sf "$service" >/dev/null 2>&1
    docker run -d --name "$SQUATTER" --network "$network" --ip "$old" \
        --entrypoint sleep nginx:alpine 600 >/dev/null

    compose up -d --force-recreate --no-deps "$service" 2>/dev/null
    new="$(address "$container" "$network")"
    log "$service came back at $new"
    if [ "$new" = "$old" ]; then
        echo "FAIL: $service kept $old; the rehearsal proves nothing" >&2
        return 1
    fi

    wait_for "$path" "$want"
    log "$path answers $want"
    docker rm -f "$SQUATTER" >/dev/null
}

cleanup

log "starting nginx with the repository template and stub upstreams"
compose up -d 2>/dev/null
started="$(docker inspect --format '{{.State.StartedAt}}' "$NGINX")"

docker logs "$NGINX" 2>&1 | grep -q 'test is successful' || {
    echo "FAIL: nginx -t did not pass at start" >&2
    docker logs "$NGINX" >&2
    exit 1
}
log "nginx -t passed at start"

wait_for /api/auth/me 401
wait_for / 200

rehearse backend fermplot-rehearsal-backend-net /api/auth/me 401
rehearse frontend fermplot-rehearsal-frontend-net / 200

if [ "$(docker inspect --format '{{.State.StartedAt}} {{.RestartCount}}' "$NGINX")" != "$started 0" ]; then
    echo "FAIL: nginx restarted during the rehearsal" >&2
    exit 1
fi
log "PASS: nginx followed both recreated upstreams without a restart"
