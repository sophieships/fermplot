#!/usr/bin/env bash
# Sourced by deploy.sh, undo-migration.sh and alpha-slot.sh.
#   take_deploy_lock <deploy directory> <script name for the message>
#   release_deploy_lock
#   deploy_lock_holder <deploy directory>   prints the process that holds the lock, if one does
# A script that holds the lock exports FERMPLOT_DEPLOY_LOCK_HELD, so the deploy.sh it runs
# does not take the lock again.

DEPLOY_LOCK=""
DEPLOY_LOCK_TAKEN=""

# /proc is readable for a process of another user, where kill -0 answers "not permitted",
# which reads the same as "gone". macOS has no /proc.
process_start() {
    if [ -r "/proc/$1/stat" ]; then
        # The command name in field 2 can hold spaces; the start time is field 22.
        sed 's/.*) //' "/proc/$1/stat" | awk '{ print $20 }'
    else
        LC_ALL=C ps -o lstart= -p "$1" 2> /dev/null | sed 's/^ *//; s/ *$//' || true
    fi
}

deploy_lock_holder() {
    lock_holder "$1/.deploy.lock"
}

# A process number alone can name a later process that got the same number.
lock_holder() {
    local entry pid start
    entry="$(cat "$1/pid" 2> /dev/null || true)"
    pid="${entry%% *}"
    start="${entry#* }"
    if [[ "$pid" =~ ^[0-9]+$ ]] && [ -n "$start" ] && [ "$(process_start "$pid")" = "$start" ]; then
        echo "$pid"
    fi
}

clear_stale_deploy_lock() (
    local holder pid_file=./pid
    cd "$DEPLOY_LOCK" || return 1
    if [ ! -s "$pid_file" ]; then
        # Older deploy scripts create the directory before they write the PID.
        sleep 2
    fi
    holder="$(lock_holder .)"
    if [ -n "$holder" ]; then
        echo "$1: process $holder holds $DEPLOY_LOCK. Nothing was changed. If the process is unrelated, remove the lock with rm -r $DEPLOY_LOCK" >&2
        return 1
    fi
    # The working directory pins the old directory. rmdir cannot remove a replacement
    # because every published lock already contains its PID file.
    if ! rm -f -- "${pid_file:?}" || ! rmdir -- "${DEPLOY_LOCK:?}" 2> /dev/null; then
        echo "$1: could not clear $DEPLOY_LOCK. Retry when the lock is free. Nothing was changed." >&2
        return 1
    fi
)

publish_deploy_lock() {
    local candidate="$1" parent="${DEPLOY_LOCK%/*}/"
    if mv -f "$candidate/.deploy.lock" "$parent" 2> /dev/null; then
        return 0
    fi
    clear_stale_deploy_lock "$2" || return 1
    if ! mv -f "$candidate/.deploy.lock" "$parent" 2> /dev/null; then
        echo "$2: another process took $DEPLOY_LOCK. Retry when the lock is free. Nothing was changed." >&2
        return 1
    fi
    echo "Took over $DEPLOY_LOCK: the process that held it is gone."
}

take_deploy_lock() {
    local directory candidate start
    if [ -n "${FERMPLOT_DEPLOY_LOCK_HELD:-}" ]; then
        return 0
    fi
    directory="$(cd "$1" && pwd -P)" || return 1
    DEPLOY_LOCK="$directory/.deploy.lock"
    start="$(process_start $$)"
    [ -n "$start" ] || return 1
    candidate="$(mktemp -d "$directory/.deploy.lock.XXXXXXXX")" || return 1
    if ! mkdir "$candidate/.deploy.lock" \
        || ! printf '%s %s\n' "$$" "$start" > "$candidate/.deploy.lock/pid" \
        || ! publish_deploy_lock "$candidate" "$2"; then
        rm -rf -- "${candidate:?}"
        return 1
    fi
    export FERMPLOT_DEPLOY_LOCK_HELD=1
    DEPLOY_LOCK_TAKEN="$candidate"
}

release_deploy_lock() {
    if [ -n "$DEPLOY_LOCK_TAKEN" ]; then
        mv -f "${DEPLOY_LOCK:?}" "${DEPLOY_LOCK_TAKEN:?}/" || return 1
        rm -rf -- "${DEPLOY_LOCK_TAKEN:?}"
        DEPLOY_LOCK_TAKEN=""
    fi
}
