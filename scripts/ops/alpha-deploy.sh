#!/usr/bin/env bash
# Routine alpha deploy, run on the Mac (docs/ops/deploy-production.md (g)):
#   alpha-deploy.sh [--allow-migration] <image-tag>
#   alpha-deploy.sh --undo --allow-migration <image-tag>
# It refuses a release that is not code-only before the stack on the box changes, syncs
# the deploy files of the tag's commit, deploys, and runs the timed smoke check. After a
# failure it goes back to the previous tag when that tag needs no migration against the
# database as it is then, starting the exact builds that ran before (repo@sha256:...), and
# otherwise it says what to do. --allow-migration records that Sophie gave her go for a
# migration release. Each deploy appends one line with the tag and the image digests on each
# side to ~/.config/fermplot/alpha-deploys.log.
# FERMPLOT_ALPHA_SSH, FERMPLOT_ALPHA_URL, FERMPLOT_ALPHA_DEPLOY_DIR and
# FERMPLOT_ALPHA_DEPLOY_LOG name another host, public URL, deploy directory and log, for
# a rehearsal. FERMPLOT_ALPHA_DEPLOY_WAIT is how many seconds to wait for a deploy whose
# ssh session dropped.

# The command lines for the box are built on this side on purpose.
# shellcheck disable=SC2029

set -euo pipefail

HOST="${FERMPLOT_ALPHA_SSH:-fermplot-alpha}"
URL="${FERMPLOT_ALPHA_URL:-https://alpha.fermplot.com}"
REMOTE_DIR="${FERMPLOT_ALPHA_DEPLOY_DIR:-/srv/fermplot/deploy}"
LOG="${FERMPLOT_ALPHA_DEPLOY_LOG:-$HOME/.config/fermplot/alpha-deploys.log}"
WAIT="${FERMPLOT_ALPHA_DEPLOY_WAIT:-1800}"
LOCK="$(dirname "$LOG")/alpha-deploy.lock"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
TOOLS=""
keep_tools=""
LOCK_REFUSED=73
STILL_RUNNING=75
STALE_PLAN=3
REACTIVATE='the active pilot plan is behind the catalogue, so refresh jobs and previews refuse. Register and activate the plan again with the steps in docs/ops/empty-database-bootstrap.md, "Pilot plan and rate results", run on the live stack (docs/ops/alpha-release.md, "Stale pilot plan").'
NGINX_FILES=(
    docker/nginx/nginx.conf.template
    docker/nginx/entrypoint.sh
    docker/nginx/maintenance.html
)
COMPOSE_FILES=(
    docker-compose.base.yml
    docker-compose.prod.yml
    docker-compose.cloudwatch.yml
)
DEPLOY_FILES=(
    "${COMPOSE_FILES[@]}"
    "${NGINX_FILES[@]}"
    scripts/ops/pg-backup-to-s3.sh
    scripts/ops/stuck-states-to-cloudwatch.sh
    scripts/ops/stuck_states_metrics.py
    scripts/ops/deploy.sh
    scripts/ops/deploy-lock.sh
    scripts/ops/stale-images.sh
    scripts/ops/detached.sh
    scripts/ops/undo-migration.sh
    scripts/ops/alpha-slot.sh
)

die() {
    echo "alpha-deploy: $*" >&2
    exit 1
}

usage() {
    die $'usage: alpha-deploy.sh [--allow-migration] <image-tag>\n       alpha-deploy.sh --undo --allow-migration <image-tag>'
}

remote() {
    ssh "$HOST" "cd $REMOTE_DIR && $1"
}

commit_of() {
    [[ "$1" =~ ^sha-([0-9a-f]{7,40})$ ]] || return 1
    git -C "$REPO" rev-parse --verify --quiet "${BASH_REMATCH[1]}^{commit}"
}

# The box classifies, deploys and goes back with this checkout's deploy.sh, not with the
# one of the tag it runs: a deploy.sh from before --classify would take the flag for a
# plain deploy, and one from before FERMPLOT_SKIP_PULL would pull on the way back.
push_tools() {
    local tool
    for tool in deploy.sh deploy-lock.sh stale-images.sh detached.sh "$@"; do
        remote "cat > $TOOLS/$tool && chmod +x $TOOLS/$tool" < "$REPO/scripts/ops/$tool" || return 1
    done
}

# Prints the env file's tag, then the tag of the backend container, then busy=<process>
# when a deploy, an undo or a slot swap runs on the box. deploy-lock.sh goes with the
# commands, so the box needs no file of this checkout before the first push.
box_state() {
    {
        cat "$REPO/scripts/ops/deploy-lock.sh"
        cat << 'STATE'
sed -n 's/^IMAGE_TAG=//p' .env.prod | tail -n 1
prefix="$(sed -n 's/^CONTAINER_PREFIX=//p' .env.prod | tail -n 1)"
image="$(docker inspect --format '{{.Config.Image}}' "${prefix:-fermplot}-backend" 2> /dev/null || true)"
echo "running=${image##*:}"
holder="$(deploy_lock_holder .)"
[ -z "$holder" ] || echo "busy=$holder"
STATE
    } | remote "bash -s"
}

present_at() {
    local commit="$1" file
    shift
    present=()
    for file in "$@"; do
        if git -C "$REPO" cat-file -e "$commit:$file" 2> /dev/null; then
            present+=("$file")
        fi
    done
}

stage_files() {
    present_at "$1" "${DEPLOY_FILES[@]}"
    git -C "$REPO" archive "$1" "${present[@]}" | remote "cat > $TOOLS/release.tar"
}

stage_compose() {
    present_at "$1" "${COMPOSE_FILES[@]}"
    git -C "$REPO" archive "$1" "${present[@]}" \
        | remote "mkdir -p $2 && tar -xf - -C $2 && printf '%s\n' $1 > $2/.commit"
}

classify() {
    remote "FERMPLOT_DEPLOY_DIR=$REMOTE_DIR FERMPLOT_COMPOSE_DIR=$2 ${3:-} $TOOLS/deploy.sh --classify $1" | tail -n 1
}

images_of() {
    local images
    images="$(remote "FERMPLOT_DEPLOY_DIR=$REMOTE_DIR FERMPLOT_COMPOSE_DIR=${2:-.} $TOOLS/deploy.sh --image-digests $1" | tail -n 1)" || return 1
    [[ "$images" =~ ^[A-Za-z0-9._/:@,-]+$ ]] || return 1
    echo "$images"
}

recorded_images() {
    local images
    images="$(awk -v tag="$1" '
        $2 == "from=" tag && $3 ~ /^from_images=.+/ { images = substr($3, 13) }
        $4 == "to=" tag && $5 ~ /^to_images=.+@sha256:/ { images = substr($5, 11) }
        END { print images }
    ' "$LOG")" || return 1
    [[ "$images" =~ ^[A-Za-z0-9._/:@,-]+$ ]] || return 1
    printf '%s\n' "$images"
}

# deploy.sh runs detached on the box, so a dropped session leaves it running; this side
# then waits for the exit status the run writes. A run that outlasts the wait is not a
# failed run: going back under it would start the old writers while it migrates.
run_detached() {
    local name status=0 deadline answer
    name="alpha-deploy-$(date -u +%Y%m%dT%H%M%SZ)-$$-$1"
    remote "FERMPLOT_DEPLOY_DIR=$REMOTE_DIR $2 $TOOLS/detached.sh $name $3" || status=$?
    [ "$status" -eq 255 ] || return "$status"
    echo "alpha-deploy: the ssh session dropped; waiting up to $WAIT s for ~/$name.log.exit on $HOST" >&2
    deadline=$((SECONDS + WAIT))
    while :; do
        if answer="$(ssh "$HOST" "if [ -e ~/$name.log.exit ]; then cat ~/$name.log.exit; elif [ -e ~/$name.log ]; then echo running; else echo absent; fi" 2> /dev/null)"; then
            if [[ "$answer" =~ ^[0-9]+$ ]]; then
                ssh "$HOST" "cat ~/$name.log" || true
                return "$answer"
            elif [ "$answer" = absent ]; then
                return 255
            fi
        fi
        if [ "$SECONDS" -ge "$deadline" ]; then
            echo "alpha-deploy: $name did not end on $HOST in $WAIT s. Follow it with: ssh $HOST tail -f ~/$name.log" >&2
            return "$STILL_RUNNING"
        fi
        sleep 5
    done
}

release() {
    local restart=no
    stage_files "$2" || return 1
    if ! git -C "$REPO" diff --quiet "$1" "$2" -- "${NGINX_FILES[@]}"; then
        restart=yes
    fi
    run_detached "$4" "${5:-}" "$TOOLS/deploy.sh --apply-release $TOOLS/release.tar $3 $restart" || return $?
    if ! git -C "$REPO" diff --quiet "$1" "$2" -- docker/nginx/app-vhost.example.conf; then
        echo "alpha-deploy: docker/nginx/app-vhost.example.conf differs; reinstall the host vhost (docs/ops/deploy-production.md (f))" >&2
    fi
}

# shellcheck disable=SC2317
cleanup() {
    if [[ "$TOOLS" =~ ^\.alpha-deploy/run\.[[:alnum:]]+$ ]] && [ -z "$keep_tools" ] \
        && [ "${status:-0}" -ne "$STILL_RUNNING" ]; then
        remote "rm -rf -- './${TOOLS:?}'" || true
    fi
    rmdir "${LOCK:?}"
}

healthy() {
    local deadline=$((SECONDS + 120)) root me
    while :; do
        root="$(curl -sL -o /dev/null -w '%{http_code}' --max-time 20 "$URL/" || true)"
        me="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$URL/api/auth/me" || true)"
        if [ "$root" = 200 ] && [ "$me" = 401 ]; then
            return 0
        fi
        if [ "$SECONDS" -ge "$deadline" ]; then
            echo "alpha-deploy: $URL/ answers $root and /api/auth/me $me after 120 s" >&2
            return 1
        fi
        sleep 2
    done
}

smoke() {
    (cd "$REPO/backend" && DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
        uv run python -m app.db.alpha_smoke --base-url "$URL")
}

# Sets checked to pass, stale-plan or fail. A stale pilot plan is a state of the data, not
# of the release: going back to the previous tag would leave the plan as stale as before.
check() {
    local status=0
    checked=fail
    healthy || return 0
    smoke || status=$?
    case "$status" in
        0) checked=pass ;;
        "$STALE_PLAN") checked=stale-plan ;;
    esac
}

record() {
    printf '%s from=%s from_images=%s to=%s to_images=%s kind=%s smoke=%s rolled_back=%s\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$previous" "$previous_images" "$tag" "$to_images" \
        "$kind" "$1" "$2" >> "$LOG"
}

refuse() {
    die "$1 The stack on the box was not touched; its tag and its deploy files are as they were."
}

prepare_tools() {
    mkdir -p "$(dirname "$LOG")"
    mkdir "$LOCK" 2> /dev/null || die "another alpha-deploy holds $LOCK; remove that directory if the run is dead"
    trap cleanup EXIT

    if ! TOOLS="$(remote 'mkdir -p .alpha-deploy && mktemp -d .alpha-deploy/run.XXXXXXXX')" \
        || ! [[ "$TOOLS" =~ ^\.alpha-deploy/run\.[[:alnum:]]+$ ]]; then
        refuse "Could not stage deploy files on $HOST."
    fi
    push_tools "$@" || refuse "The deploy tools did not reach $HOST."
}

undo_release() {
    local copy_tag
    prepare_tools undo-migration.sh
    copy_tag="$(remote "FERMPLOT_DEPLOY_DIR=$REMOTE_DIR $TOOLS/undo-migration.sh --copy-tag")"
    [ "$copy_tag" = "$tag" ] || refuse "You asked to undo to $tag, but the copy records $copy_tag."
    stage_compose "$commit" "$TOOLS/back" || refuse "The Compose files for $tag did not reach $HOST."
    stage_files "$commit" || refuse "The deploy files for $tag did not reach $HOST."
    keep_tools=1
    run_detached undo "FERMPLOT_COMPOSE_DIR=$TOOLS/back" \
        "$TOOLS/undo-migration.sh --yes $TOOLS/release.tar" || return $?
    keep_tools=""
    check
    case "$checked" in
        pass) echo "Undid the migration and checked $tag." ;;
        stale-plan) die "Restored $tag, but $REACTIVATE" ;;
        *) die "Restored $tag, but its smoke check failed. Do not run the undo again." ;;
    esac
}

allow_migration=""
undo=""
tag=""
for argument in "$@"; do
    case "$argument" in
        --allow-migration) allow_migration=1 ;;
        --undo) undo=1 ;;
        -*) usage ;;
        *)
            [ -z "$tag" ] || usage
            tag="$argument"
            ;;
    esac
done
[ -n "$tag" ] || usage
if [ -n "$undo" ] && [ -z "$allow_migration" ]; then
    die "An undo needs Sophie's go. Run again with --allow-migration when she gave it."
fi

commit="$(commit_of "$tag")" || die "$tag does not name a commit in $REPO. A tag is sha-<short commit>; fetch main first."
state="$(box_state)" || die "$HOST did not answer, or $REMOTE_DIR/.env.prod is missing. Nothing was changed."
env_tag="$(sed -n '1p' <<< "$state")"
running_tag="$(sed -n 's/^running=//p' <<< "$state")"
[[ -n "$env_tag" && "$env_tag" != running=* ]] || die "$HOST:$REMOTE_DIR/.env.prod sets no IMAGE_TAG"
holder="$(sed -n 's/^busy=//p' <<< "$state")"
if [ -n "$holder" ]; then
    die "process $holder on $HOST holds $REMOTE_DIR/.deploy.lock. Wait for it to end; nothing was changed. If the process is unrelated, remove the lock with: ssh $HOST rm -r $REMOTE_DIR/.deploy.lock"
fi
if [ -n "$undo" ]; then
    undo_release
    exit 0
fi
# The env file names another tag than the container after a deploy that stopped before
# it started its containers. Only a deploy of one of the two says which one is meant.
previous="${running_tag:-$env_tag}"
if [ "$previous" != "$env_tag" ] && [ "$tag" != "$env_tag" ] && [ "$tag" != "$previous" ]; then
    die "the backend container on $HOST runs $previous and .env.prod names $env_tag: an earlier deploy did not finish, so there is no one tag to go back to. Deploy one of the two first: scripts/ops/alpha-deploy.sh $env_tag finishes that deploy, and scripts/ops/alpha-deploy.sh $previous goes back to the tag that runs. Nothing was changed."
fi
if [ "$previous" != "$env_tag" ]; then
    echo "The backend container on $HOST runs $previous and .env.prod names $env_tag: an earlier deploy did not finish."
fi
# A deploy that this script left running has ended, and the box runs its tag. The log
# line of that run has the tag from before it and its kind.
resumed_kind=""
if [ "$previous" = "$tag" ] && [ -f "$LOG" ]; then
    last="$(tail -n 1 "$LOG")"
    if [[ "$last" == *" to=$tag "*"kind="*" smoke=still-running rolled_back=no" ]]; then
        previous="$(sed -n 's/.* from=\([^ ]*\) .*/\1/p' <<< "$last")"
        resumed_kind="$(sed -n 's/.* kind=\([^ ]*\) .*/\1/p' <<< "$last")"
        echo "The last run left the deploy of $tag running. $previous is the tag from before it."
    fi
fi
previous_commit="$(commit_of "$previous")" || die "the live tag $previous does not name a commit in $REPO, so a failed deploy could not put its deploy files back. Nothing was changed."

echo "Live: $previous. Deploying: $tag."
prepare_tools
FORWARD_COMPOSE="$TOOLS/forward"
BACK_COMPOSE="$TOOLS/back"
stage_compose "$commit" "$FORWARD_COMPOSE" || refuse "The Compose files for $tag did not reach $HOST."
forward_env=""
if [ "$previous" != "$tag" ] && [ -f "$LOG" ] && forward_images="$(recorded_images "$tag")"; then
    forward_env="FERMPLOT_IMAGE_DIGESTS=$forward_images"
fi
kind="$(classify "$tag" "$FORWARD_COMPOSE" "$forward_env")" || refuse "deploy.sh --classify failed for $tag."
case "$kind" in
    code-only) ;;
    migration)
        [ -n "$allow_migration" ] || refuse "$tag carries a migration, which needs Sophie's go. Run again with --allow-migration when she gave it."
        ;;
    rebuild)
        refuse "$tag reads another data generation, so it goes through a slot rebuild (docs/ops/empty-database-bootstrap.md)."
        ;;
    behind)
        refuse "$tag does not know the revision the database is at: the database was migrated by a later release. Undo that migration first (docs/ops/alpha-release.md)."
        ;;
    *) refuse "deploy.sh --classify printed '$kind' for $tag." ;;
esac
forward_env="${forward_env:+$forward_env }FERMPLOT_APPROVED_DEPLOY_KIND=$kind"
stage_compose "$previous_commit" "$BACK_COMPOSE" || refuse "The Compose files for $previous did not reach $HOST."
if [ -n "$resumed_kind" ]; then
    previous_images="$(recorded_images "$previous")" || refuse "the log has no registry digests for $previous."
    kind="$resumed_kind"
else
    previous_images="$(images_of "$previous" "$BACK_COMPOSE")" \
        || refuse "the box has no registry digest for the images of $previous, so a failed deploy could not start that exact build again."
fi
echo "$tag is a $kind release."

status=0
release "$previous_commit" "$commit" "$tag" forward "$forward_env FERMPLOT_ROLLBACK_IMAGE_DIGESTS=$previous_images" || status=$?
to_images=none
if [ "$status" -eq "$LOCK_REFUSED" ]; then
    refuse "Could not take the deploy lock on $HOST. Wait for it to be free and run this command again."
fi
if [ "$status" -eq "$STILL_RUNNING" ]; then
    record still-running no
    die "deploy.sh for $tag is still running on the box, so nothing was put back. When it ends, run this command again: it finds $tag deployed, runs the smoke check and, after a failure, takes the way back to $previous."
fi
to_images="$(images_of "$tag")" || to_images=none
result=not-run
if [ "$status" -eq 0 ]; then
    check
    result="$checked"
fi
if [ "$result" = pass ]; then
    record pass no
    echo "Deployed $tag."
    exit 0
fi
if [ "$result" = stale-plan ]; then
    record stale-plan no
    die "Deployed $tag, but $REACTIVATE"
fi

if [ "$result" = fail ]; then
    problem="the smoke check failed on $tag"
else
    problem="the deploy of $tag failed"
fi
if [ "$previous" = "$tag" ]; then
    record "$result" no
    die "$problem, and it was already the live tag, so there is no tag to go back to."
fi
back_env="FERMPLOT_SKIP_PULL=1 FERMPLOT_IMAGE_DIGESTS=$previous_images"
back="$(classify "$previous" "$BACK_COMPOSE" "$back_env")" || back=unknown
if [ "$back" != code-only ]; then
    record "$result" no
    echo "alpha-deploy: $problem. Nothing was put back." >&2
    if [ "$kind" = migration ] && [ "$back" = behind ]; then
        echo "$previous does not know the revision the database is at now, so the code alone cannot go back." >&2
        echo "If deploy.sh stopped partway through the migration, a rerun resumes it:" >&2
        echo "  scripts/ops/alpha-deploy.sh --allow-migration $tag" >&2
        echo "Read the undo preview to confirm the copy's tag." >&2
        echo "  ssh $HOST 'cd $REMOTE_DIR && ./scripts/ops/undo-migration.sh'" >&2
        echo "After Sophie's go, run the Mac command from the preview." >&2
        echo "  scripts/ops/alpha-deploy.sh --undo --allow-migration $previous" >&2
    else
        echo "The box did not classify $previous as code-only against the database as it is now (it answered '$back'), so alpha-deploy cannot tell if the code alone can go back." >&2
        echo "Read the newest ~/alpha-deploy-*.log on $HOST. When the box answers, go back with:" >&2
        echo "  scripts/ops/alpha-deploy.sh $previous" >&2
    fi
    exit 1
fi

echo "alpha-deploy: $problem; going back to $previous." >&2
rolled_back=failed
status=0
release "$commit" "$previous_commit" "$previous" back "$back_env FERMPLOT_APPROVED_DEPLOY_KIND=code-only" || status=$?
if [ "$status" -eq "$STILL_RUNNING" ]; then
    rolled_back=still-running
elif [ "$status" -eq 0 ]; then
    check
    [ "$checked" = fail ] || rolled_back=yes
fi
record "$result" "$rolled_back"
if [ "$rolled_back" = yes ] && [ "$checked" = stale-plan ]; then
    die "$problem. $previous is live again and passes the smoke check, but $REACTIVATE"
fi
case "$rolled_back" in
    yes) die "$problem. $previous is live again and passes the smoke check." ;;
    still-running) die "$problem, and the deploy that goes back to $previous is still running on the box. When it ends, run: scripts/ops/alpha-deploy.sh $previous" ;;
    *) die "$problem, and going back to $previous failed too. Alpha needs attention: ssh $HOST and read the newest ~/alpha-deploy-*.log." ;;
esac
