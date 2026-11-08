#!/usr/bin/env bash
# Stuck-state report -> CloudWatch, every 15 minutes from root's crontab on the deploy host
# (docs/ops/stuck-states.md). Publishes nothing when the report cannot be produced or read,
# so the fermplot-stuck-states-missed alarm fires instead of a false zero.

set -euo pipefail

# cron's PATH lacks docker and aws.
PATH="$PATH:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
ENV_FILE="${FERMPLOT_ENV_FILE:-$DEPLOY_DIR/.env.prod}"
LOG_FILE="${FERMPLOT_STUCK_STATES_LOG:-/var/log/fermplot-stuck-states.log}"
# Beside the alarms and the SNS topic they notify, not the instance's us-west-1.
METRIC_REGION="${FERMPLOT_STUCK_STATES_METRIC_REGION:-us-east-1}"
IMDS="http://169.254.169.254/latest"

exec >>"$LOG_FILE" 2>&1

log() {
    printf '%s %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"
}

fail() {
    log "FAILED: $*"
    exit 1
}

[ -d "$DEPLOY_DIR" ] || fail "no deploy directory at $DEPLOY_DIR"
[ -r "$ENV_FILE" ] || fail "cannot read $ENV_FILE"

token="$(curl -sf -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')" \
    || fail "no IMDSv2 token"
INSTANCE_ID="$(curl -sf -H "X-aws-ec2-metadata-token: $token" "$IMDS/meta-data/instance-id")" \
    || fail "no instance id from IMDS"
[ -n "$INSTANCE_ID" ] || fail "IMDS returned an empty instance id"

cd "$DEPLOY_DIR"

# Inside response-runtime so the live boot and PID namespace are the runtime's.
report="$(docker compose --env-file "$ENV_FILE" \
        -f docker-compose.base.yml -f docker-compose.prod.yml \
        exec -T response-runtime python -m app.db.stuck_states)" \
    || fail "the stuck-state report exited non-zero"

metric_data="$(printf '%s' "$report" | python3 -I "$SCRIPT_DIR/stuck_states_metrics.py" "$INSTANCE_ID")" \
    || fail "the stuck-state report could not be read; nothing published"

aws cloudwatch put-metric-data --region "$METRIC_REGION" --namespace fermplot/capacity \
    --metric-data "$metric_data" \
    || fail "the stuck-state metrics and heartbeat were not published"

log "published"
