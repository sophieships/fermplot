#!/usr/bin/env bash
# Nightly production database backup: pg_dump -> gzip -> S3.
#
# WHERE  On the deploy host (EC2 i-0ab27fa9e27c069f1), as root. It needs the
#        instance profile `fermplot-beta-backup`, whose inline policy
#        `fermplot-backups-write-only` grants s3:PutObject and s3:ListBucket on
#        this bucket and nothing else - so this script can write and list, and
#        cannot read a backup back. Restoring is a separate, deliberate act from
#        a machine with full credentials: scripts/ops/pg-restore-rehearsal.sh.
# WHEN   From root's crontab, nightly:
#
#          17 9 * * * /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh
#
#        09:17 UTC. Off the hour because every cron on every box fires at :00,
#        and in the small hours of US Pacific, which is when this deployment is
#        idle. One object per UTC day, overwritten if the script runs twice -
#        bucket versioning keeps the earlier copy for 7 days, and the lifecycle
#        rule expires current objects at 35 days.
#
# Failure is loud by cron's rules: a non-zero exit mails root, and every line of
# output is appended to the log below either way.
#
# See docs/ops/deploy-production.md for install, restore, and the S3/IAM shape.

set -euo pipefail

# cron runs with a near-empty PATH; docker and aws are not on it.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PATH

DEPLOY_DIR="${FERMPLOT_DEPLOY_DIR:-/srv/fermplot/deploy}"
ENV_FILE="${FERMPLOT_ENV_FILE:-$DEPLOY_DIR/.env.prod}"
BUCKET="${FERMPLOT_BACKUP_BUCKET:-fermplot-backups-695259538164}"
PREFIX="${FERMPLOT_BACKUP_PREFIX:-beta}"
LOG_FILE="${FERMPLOT_BACKUP_LOG:-/var/log/fermplot-backup.log}"

# Everything from here on is logged. Appended, not truncated: this file is the
# only evidence that last week's backups happened.
exec >>"$LOG_FILE" 2>&1

log() {
    printf '%s %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"
}

fail() {
    log "FAILED: $*"
    exit 1
}

# Reads one name out of the env file without sourcing it. Sourcing would run
# whatever the file contains as shell and would also drag POSTGRES_PASSWORD into
# this process's environment, where it would be visible to anyone who can read
# /proc. Only the last assignment of a name counts, matching how compose reads it.
env_value() {
    local name="$1" line
    line="$(grep -E "^[[:space:]]*${name}=" "$ENV_FILE" | tail -n 1)" || return 1
    line="${line#*=}"
    # Strip one matched pair of surrounding quotes, the only quoting an env file uses.
    if [[ "$line" == \"*\" || "$line" == \'*\' ]]; then
        line="${line:1:${#line}-2}"
    fi
    printf '%s' "$line"
}

[ -d "$DEPLOY_DIR" ] || fail "no deploy directory at $DEPLOY_DIR"
[ -r "$ENV_FILE" ] || fail "cannot read $ENV_FILE"

POSTGRES_USER="$(env_value POSTGRES_USER)" || fail "no POSTGRES_USER in $ENV_FILE"
POSTGRES_DB="$(env_value POSTGRES_DB)" || fail "no POSTGRES_DB in $ENV_FILE"
[ -n "$POSTGRES_USER" ] && [ -n "$POSTGRES_DB" ] || fail "POSTGRES_USER or POSTGRES_DB is empty in $ENV_FILE"

KEY="$PREFIX/$(date -u +%F).sql.gz"
DESTINATION="s3://$BUCKET/$KEY"

log "backing up database '$POSTGRES_DB' as role '$POSTGRES_USER' to $DESTINATION"

cd "$DEPLOY_DIR"

# `exec -T`: no TTY under cron, and pg_dump's output is the payload of the pipe.
# The dump goes over the container's unix socket, which the postgres image's
# generated pg_hba.conf trusts, so no password crosses a command line or lands in
# this process's environment.
#
# set -o pipefail is what makes this safe: without it a pg_dump that dies partway
# still leaves aws uploading whatever gzip managed to produce, and the exit status
# is aws's cheerful 0. The result would be a truncated dump that looks like a
# backup until the day someone needs it.
if ! docker compose --env-file "$ENV_FILE" \
        -f docker-compose.base.yml -f docker-compose.prod.yml \
        exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" \
        | gzip -9 \
        | aws s3 cp - "$DESTINATION" --only-show-errors; then
    fail "pg_dump | gzip | aws s3 cp pipeline returned non-zero; $DESTINATION is not trustworthy"
fi

# Prove the object is really in the bucket rather than trusting the exit status
# above: `aws s3 ls` on a key that does not exist exits non-zero.
log "uploaded:"
aws s3 ls "$DESTINATION" --human-readable || fail "$DESTINATION is not listed after upload"

log "recent backups:"
aws s3 ls "s3://$BUCKET/$PREFIX/" --human-readable | tail -n 7

log "done"
