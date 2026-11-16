#!/usr/bin/env bash
# Run the host vhost in nginx:alpine with a self-signed certificate and check that an
# unreachable app gets the maintenance page as a 503, while the app's own responses,
# its 503 included, pass through unchanged. Rerunnable: it removes what it started.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/fermplot-maintenance-rehearsal.XXXXXX")"
VHOST=fermplot-rehearsal-vhost
STUB=fermplot-rehearsal-stub
URL="https://127.0.0.1:18443"

remove_containers() {
    docker rm -f fermplot-rehearsal-stub fermplot-rehearsal-vhost >/dev/null 2>&1 || true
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
        -H 'Host: alpha.fermplot.com' "$@"
}

header() {
    grep -i "^$1:" "$SCRATCH/headers" | cut -d' ' -f2- | tr -d '\r'
}

wait_up() {
    for _ in $(seq 1 30); do
        curl -sk -o /dev/null "$URL/" && return 0
        sleep 1
    done
    docker logs "$VHOST" >&2
    fail "the vhost did not answer within 30 s"
}

expect_page() {
    local code
    code="$(request "$@")"
    [ "$code" = 503 ] || fail "$* answered $code, wanted 503"
    cmp -s "$SCRATCH/body" "$ROOT/docker/nginx/maintenance.html" || fail "$* body is not the page"
    [ "$(header Retry-After)" = 120 ] || fail "$* has no Retry-After: 120"
    [ "$(header Cache-Control)" = no-store ] || fail "$* has no Cache-Control: no-store"
    log "$* -> 503, the page, Retry-After 120, Cache-Control no-store"
}

expect_passthrough() {
    local want=$1 body=$2 code
    shift 2
    code="$(request "$@")"
    [ "$code" = "$want" ] || fail "$* answered $code, wanted $want"
    [ "$(cat "$SCRATCH/body")" = "$body" ] || fail "$* body was $(cat "$SCRATCH/body")"
    log "$* -> $code $body"
}

mkdir -p "$SCRATCH/conf" "$SCRATCH/ssl" "$SCRATCH/www" "$SCRATCH/stub"
cp "$ROOT/docker/nginx/app-vhost.example.conf" "$SCRATCH/conf/vhost.conf"
cp "$ROOT/docker/nginx/maintenance.html" "$SCRATCH/www/maintenance.html"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=alpha.fermplot.com' \
    -keyout "$SCRATCH/ssl/fermplot.key" -out "$SCRATCH/ssl/fermplot.pem" 2>/dev/null
cat >"$SCRATCH/stub/stub.conf" <<'EOF'
server {
    listen 127.0.0.1:8080;
    default_type application/json;
    location /api/ { return 503 '{"detail":"draining"}'; }
    location / { return 200 '{"ok":true}'; }
}
EOF

remove_containers

log "starting the vhost with nothing on 127.0.0.1:8080"
docker run -d --name "$VHOST" -p 127.0.0.1:18443:443 \
    -v "$SCRATCH/conf:/etc/nginx/conf.d:ro" \
    -v "$SCRATCH/ssl:/etc/ssl/cloudflare:ro" \
    -v "$SCRATCH/www:/var/www/fermplot:ro" \
    nginx:alpine >/dev/null
docker exec "$VHOST" nginx -t 2>&1 | grep -q 'test is successful' || fail "nginx -t"
wait_up

expect_page "$URL/"
expect_page "$URL/api/auth/me"
expect_page -X POST "$URL/api/auth/login"
code="$(request "$URL/fermplot-maintenance.html")"
[ "$code" = 404 ] || fail "a direct request for the page answered $code, wanted 404"
log "$URL/fermplot-maintenance.html -> 404"

log "starting a stub app on 127.0.0.1:8080 in the vhost's network namespace"
docker run -d --name "$STUB" --network "container:$VHOST" \
    -v "$SCRATCH/stub:/etc/nginx/conf.d:ro" nginx:alpine >/dev/null
for _ in $(seq 1 30); do
    [ "$(request "$URL/")" = 200 ] && break
    sleep 1
done

expect_passthrough 503 '{"detail":"draining"}' "$URL/api/auth/me"
[ -z "$(header Retry-After)$(header Cache-Control)" ] || fail "the app's 503 gained headers"
expect_passthrough 200 '{"ok":true}' "$URL/"
[ -z "$(header Retry-After)" ] || fail "the app's 200 carries Retry-After"

log "PASS"
