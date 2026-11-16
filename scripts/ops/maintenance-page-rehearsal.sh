#!/usr/bin/env bash
# Run the host vhost and the compose nginx template in nginx:alpine and check that an
# unreachable upstream gets the maintenance page as a 503, that a missing page file still
# gives a 503, and that the upstreams' own responses pass through unchanged. Rerunnable: it
# removes what it started.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/fermplot-maintenance-rehearsal.XXXXXX")"
PAGE="$ROOT/docker/nginx/maintenance.html"
NET=fermplot-rehearsal-maintenance-net
HOST_URL="https://127.0.0.1:18443"
COMPOSE_URL="http://127.0.0.1:18081"

remove_containers() {
    docker rm -f fermplot-rehearsal-vhost fermplot-rehearsal-app \
        fermplot-rehearsal-compose fermplot-rehearsal-backend >/dev/null 2>&1 || true
    docker network rm fermplot-rehearsal-maintenance-net >/dev/null 2>&1 || true
}

cleanup() {
    remove_containers
    rm -rf "${SCRATCH:?}"
}
trap cleanup EXIT

log() {
    printf '==> %s\n' "$*"
}

fail() {
    echo "FAIL: $*" >&2
    exit 1
}

request() {
    curl -sk -o "$SCRATCH/body" -D "$SCRATCH/headers" -w '%{http_code}' \
        -H 'Host: alpha.fermplot.com' "$@" || true
}

header() {
    grep -i "^$1:" "$SCRATCH/headers" | cut -d' ' -f2- | tr -d '\r' || true
}

wait_for() {
    local url=$1 want=$2 code=""
    for _ in $(seq 1 30); do
        code="$(request "$url")"
        [ "$code" = "$want" ] && return 0
        sleep 1
    done
    fail "$url answered $code after 30 s, wanted $want"
}

expect_page() {
    local code
    code="$(request "$@")"
    [ "$code" = 503 ] || fail "$* answered $code, wanted 503"
    cmp -s "$SCRATCH/body" "$PAGE" || fail "$* body is not the page"
    [ "$(header Retry-After)" = 120 ] || fail "$* has no Retry-After: 120"
    [ "$(header Cache-Control)" = no-store ] || fail "$* has no Cache-Control: no-store"
    log "$* -> 503, the page, Retry-After 120, Cache-Control no-store"
}

expect_bare_503() {
    local code
    code="$(request "$@")"
    [ "$code" = 503 ] || fail "$* answered $code, wanted 503"
    ! cmp -s "$SCRATCH/body" "$PAGE" || fail "$* served the page it should not have"
    log "$* -> 503 without the page ($(wc -c <"$SCRATCH/body" | tr -d ' ') bytes)"
}

expect_passthrough() {
    local want=$1 body=$2 code
    shift 2
    code="$(request "$@")"
    [ "$code" = "$want" ] || fail "$* answered $code, wanted $want"
    [ "$(cat "$SCRATCH/body")" = "$body" ] || fail "$* body was $(cat "$SCRATCH/body")"
    [ -z "$(header Retry-After)$(header Cache-Control)" ] || fail "$* gained headers"
    log "$* -> $code $body"
}

stub() {
    local name=$1 dir="$SCRATCH/$1"
    shift
    mkdir -p "$dir"
    cat >"$dir/stub.conf"
    docker run -d --name "fermplot-rehearsal-$name" "$@" \
        -v "$dir:/etc/nginx/conf.d:ro" nginx:alpine >/dev/null
}

vhost() {
    docker run -d --name fermplot-rehearsal-vhost -p 127.0.0.1:18443:443 \
        -v "$SCRATCH/vhost:/etc/nginx/conf.d:ro" \
        -v "$SCRATCH/ssl:/etc/ssl/cloudflare:ro" \
        -v "$1:/var/www/fermplot:ro" \
        nginx:alpine >/dev/null
    wait_for "$HOST_URL/" 503
}

compose_nginx() {
    docker run -d --name fermplot-rehearsal-compose --network "$NET" -p 127.0.0.1:18081:80 \
        -v "$ROOT/docker/nginx/nginx.conf.template:/etc/nginx/nginx.conf.template:ro" \
        -v "$ROOT/docker/nginx/entrypoint.sh:/docker-entrypoint.sh:ro" \
        "$@" --entrypoint /docker-entrypoint.sh nginx:alpine >/dev/null
    wait_for "$COMPOSE_URL/" 503
}

mkdir -p "$SCRATCH/vhost" "$SCRATCH/ssl" "$SCRATCH/www" "$SCRATCH/empty"
cp "$ROOT/docker/nginx/app-vhost.example.conf" "$SCRATCH/vhost/vhost.conf"
cp "$PAGE" "$SCRATCH/www/maintenance.html"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=alpha.fermplot.com' \
    -keyout "$SCRATCH/ssl/fermplot.key" -out "$SCRATCH/ssl/fermplot.pem" 2>/dev/null

remove_containers
docker network create "$NET" >/dev/null

log "host vhost, nothing on 127.0.0.1:8080"
vhost "$SCRATCH/www"
expect_page "$HOST_URL/"
expect_page "$HOST_URL/api/auth/me"
expect_page -X POST "$HOST_URL/api/auth/login"
code="$(request "$HOST_URL/fermplot-maintenance.html")"
[ "$code" = 404 ] || fail "a direct request for the page answered $code, wanted 404"
log "$HOST_URL/fermplot-maintenance.html -> 404"

log "host vhost, stub app on 127.0.0.1:8080"
stub app --network container:fermplot-rehearsal-vhost <<'EOF'
server {
    listen 127.0.0.1:8080;
    default_type application/json;
    location /api/ { return 503 '{"detail":"draining"}'; }
    location / { return 200 '{"ok":true}'; }
}
EOF
wait_for "$HOST_URL/" 200
expect_passthrough 503 '{"detail":"draining"}' "$HOST_URL/api/auth/me"
expect_passthrough 200 '{"ok":true}' "$HOST_URL/"
docker rm -f fermplot-rehearsal-app fermplot-rehearsal-vhost >/dev/null

log "host vhost, no page file"
vhost "$SCRATCH/empty"
expect_bare_503 "$HOST_URL/"
docker rm -f fermplot-rehearsal-vhost >/dev/null

log "compose nginx, no backend and no frontend"
compose_nginx -v "$PAGE:/var/www/fermplot/maintenance.html:ro"
expect_page "$COMPOSE_URL/"
expect_page "$COMPOSE_URL/api/auth/me"

log "compose nginx, stub backend"
stub backend --network "$NET" --network-alias backend <<'EOF'
server {
    listen 8000;
    default_type application/json;
    location = /api/slow { return 504 '{"code":"deadline_exceeded"}'; }
    location = /api/broken { return 502 '{"detail":"broken"}'; }
    location = /api/draining { return 503 '{"detail":"draining"}'; }
    location / { return 200 '{"ok":true}'; }
}
EOF
wait_for "$COMPOSE_URL/api/auth/me" 200
expect_passthrough 504 '{"code":"deadline_exceeded"}' "$COMPOSE_URL/api/slow"
expect_passthrough 502 '{"detail":"broken"}' "$COMPOSE_URL/api/broken"
expect_passthrough 503 '{"detail":"draining"}' "$COMPOSE_URL/api/draining"
expect_passthrough 200 '{"ok":true}' "$COMPOSE_URL/api/auth/me"
docker rm -f fermplot-rehearsal-backend fermplot-rehearsal-compose >/dev/null

log "compose nginx, no page file"
compose_nginx
expect_bare_503 "$COMPOSE_URL/api/auth/me"

log "PASS"
