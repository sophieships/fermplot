#!/usr/bin/env bash
set -euo pipefail
log=/var/log/fermplot-check.log
trap 'echo "{\"result\":\"FAILED\"}" >>"$log"' ERR
cd /srv/fermplot/deploy
mountpoint -q /srv/fermplot
for path in / /srv/fermplot; do
    free=$(df --output=avail -B1 "$path" | tail -1)
    (( free >= 3221225472 ))
done
# The missing-check alarm still fires for a deploy that never releases the lock.
if [[ -d .deploy.lock ]]; then exit 0; fi
compose=(docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml)
mail_backend=$("${compose[@]}" exec -T backend printenv EMAIL_BACKEND)
if [[ ${mail_backend,,} =~ ^[[:space:]]*ses[[:space:]]*$ ]]; then
    systemctl is-active --quiet fermplot-mail.timer
    python3 -I - <<'PY'
import base64, json, time
from pathlib import Path
payload = Path("/srv/fermplot/backend-data/mail.jwt").read_bytes().split(b".")[1]
claims = json.loads(base64.urlsafe_b64decode(payload + b"==="))
if claims["exp"] <= time.time() + 120 or claims["aud"] != "fermplot-gce-mail":
    raise SystemExit("Mail identity expires before the next refresh or has the wrong audience")
PY
fi
origin_status() {
    curl -sS --max-time 15 --resolve alpha.fermplot.com:443:127.0.0.1 \
        --cacert /etc/ssl/cloudflare/origin-ca.pem -o /dev/null -w '%{http_code}' "https://alpha.fermplot.com$1"
}
[[ $(origin_status /) == 200 ]]
[[ $(origin_status /api/auth/me) == 401 ]]
"${compose[@]}" exec -T backend python -c '
import json, socket, urllib.request
for host in ("sts.us-east-1.amazonaws.com", "email.us-east-1.amazonaws.com"):
    socket.getaddrinfo(host, 443)
with urllib.request.urlopen("http://localhost:8000/health", timeout=5) as response:
    health = json.load(response)
if health["status"] != "healthy" or health["database"] != "connected":
    raise SystemExit("API or database unhealthy")
'
"${compose[@]}" exec -T worker python -m app.db.stuck_states |
    python3 -I scripts/ops/stuck_states_metrics.py gce |
    jq -e 'any(.[]; .MetricName == "stuck_rows" and (.Dimensions | length) == 1 and .Value == 0)' >/dev/null
echo '{"result":"check passed"}' >>"$log"
