#!/usr/bin/env bash
# Nightly production backup: pg_dump -> gzip -> S3, from root's crontab on the deploy host
# (docs/ops/deploy-production.md). The instance profile grants s3:PutObject and s3:ListBucket
# but not s3:GetObject, so this box cannot read a backup back; restores run from a workstation via
# scripts/ops/pg-restore-rehearsal.sh.

set -euo pipefail

# cron's PATH lacks docker and aws.
PATH="$PATH:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
ENV_FILE="${FERMPLOT_ENV_FILE:-$DEPLOY_DIR/.env.prod}"
BUCKET="${FERMPLOT_BACKUP_BUCKET:-}"
PREFIX="${FERMPLOT_BACKUP_PREFIX:-alpha}"
LOG_FILE="${FERMPLOT_BACKUP_LOG:-/var/log/fermplot-backup.log}"
# Beside the alarm that watches the heartbeat and the SNS topic it notifies.
METRIC_REGION="${FERMPLOT_BACKUP_METRIC_REGION:-us-east-1}"

# Appended, not truncated: this log is the only evidence that earlier backups ran.
exec >>"$LOG_FILE" 2>&1

log() {
    printf '%s %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"
}

fail() {
    log "FAILED: $*"
    exit 1
}

suffix=""
if (( $# )); then
    [[ $# == 2 && "$1" == --suffix ]] || fail "usage: pg-backup-to-s3.sh [--suffix <text>]"
    [[ "$2" =~ ^[A-Za-z0-9._-]+$ ]] || fail "--suffix must match [A-Za-z0-9._-]+"
    suffix="$2"
fi

# Not sourced: sourcing would run the file as shell and put POSTGRES_PASSWORD in this
# process's environment (visible via /proc). The last assignment wins, as compose reads it.
env_value() {
    local name="$1" line
    line="$(grep -E "^[[:space:]]*${name}=" "$ENV_FILE" | tail -n 1)" || return 1
    line="${line#*=}"
    if [[ "$line" == \"*\" || "$line" == \'*\' ]]; then
        line="${line:1:${#line}-2}"
    fi
    printf '%s' "$line"
}

aws_cli="${FERMPLOT_BACKUP_AWS:-aws}"
if [[ -n "${FERMPLOT_BACKUP_AWS:-}" ]]; then
    [[ "$aws_cli" == /* && -x "$aws_cli" ]] || fail "FERMPLOT_BACKUP_AWS must name an absolute executable path"
    version="$("$aws_cli" --version 2>&1)" || fail "cannot read the backup AWS CLI version"
    if [[ ! "$version" =~ ^aws-cli/2[.]([0-9]+)[.]([0-9]+)([[:space:]]|$) ]] ||
        (( BASH_REMATCH[1] < 34 || (BASH_REMATCH[1] == 34 && BASH_REMATCH[2] < 54) )); then
        fail "the selected AWS CLI must be version 2.34.54 or a later v2 release"
    fi
fi

account="$("$aws_cli" sts get-caller-identity --query Account --output text)" \
    || fail "aws sts get-caller-identity failed"
[[ "$account" =~ ^[0-9]{12}$ ]] || fail "aws sts get-caller-identity returned no account id"
BUCKET="${BUCKET:-fermplot-backups-$account}"

# s3 cp and s3 ls cannot check the bucket owner, so check it before the first write.
"$aws_cli" s3api head-bucket --bucket "$BUCKET" --expected-bucket-owner "$account" \
    || fail "bucket $BUCKET is missing or not owned by the caller's account"

[ -d "$DEPLOY_DIR" ] || fail "no deploy directory at $DEPLOY_DIR"
[ -r "$ENV_FILE" ] || fail "cannot read $ENV_FILE"

POSTGRES_USER="$(env_value POSTGRES_USER)" || fail "no POSTGRES_USER in $ENV_FILE"
POSTGRES_DB="$(env_value POSTGRES_DB)" || fail "no POSTGRES_DB in $ENV_FILE"
[ -n "$POSTGRES_USER" ] && [ -n "$POSTGRES_DB" ] || fail "POSTGRES_USER or POSTGRES_DB is empty in $ENV_FILE"

KEY="$PREFIX/$(date -u +%F)${suffix:+-$suffix}.sql.gz"
DESTINATION="s3://$BUCKET/$KEY"

# A keyed listing can include longer keys, and an empty result exits 1.
list_backup() {
    local listing status=0
    listing="$("$aws_cli" s3 ls "$DESTINATION")" || status=$?
    [[ "$status" == 0 || "$status" == 1 ]] || return "$status"
    awk -v name="${KEY##*/}" 'match($0, /^[^ ]+ +[^ ]+ +[0-9]+ /) && substr($0, RLENGTH + 1) == name' <<<"$listing"
}

existing="$(list_backup)" || fail "cannot list $DESTINATION"
[[ -z "$existing" ]] || fail "$DESTINATION already exists"

log "backing up database '$POSTGRES_DB' as role '$POSTGRES_USER' to $DESTINATION"

cd "$DEPLOY_DIR"

# `exec -T`: no TTY under cron and stdout is the pipe payload. The dump goes over the
# container's unix socket (trusted by the image's pg_hba.conf), so no password is passed.
# `set -o pipefail` is what makes a partial pg_dump fail instead of uploading a truncated dump under aws's exit 0.
if ! docker compose --env-file "$ENV_FILE" \
        -f docker-compose.base.yml -f docker-compose.prod.yml \
        exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" \
        | gzip -9 \
        | "$aws_cli" s3 cp - "$DESTINATION" --only-show-errors; then
    fail "pg_dump | gzip | aws s3 cp pipeline returned non-zero; $DESTINATION is not trustworthy"
fi

uploaded="$(list_backup)" && [[ -n "$uploaded" ]] || fail "$DESTINATION is not listed after upload"
log "uploaded:"
printf '%s\n' "$uploaded"

# The alarm fermplot-backup-missed fires when this heartbeat is absent for 26 hours.
"$aws_cli" cloudwatch put-metric-data --region "$METRIC_REGION" --namespace fermplot/capacity \
    --metric-name backup_succeeded --dimensions "Prefix=$PREFIX" --value 1 --unit Count \
    || fail "backup verified but the heartbeat was not published"

log "recent backups:"
TZ=UTC "$aws_cli" s3 ls "s3://$BUCKET/$PREFIX/" --human-readable \
    | awk '$NF ~ /\.sql\.gz$/' | LC_ALL=C sort -k1,1 -k2,2 | tail -n 7

log "done"
