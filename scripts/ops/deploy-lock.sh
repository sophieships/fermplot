#!/usr/bin/env bash
# Sourced by deploy.sh, undo-migration.sh and alpha-slot.sh. One of them changes the live
# stack at a time: the run holds the directory .deploy.lock in the deploy directory, and
# the file pid in it names the process and when that process started.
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

# A process number alone can name a later process that got the same number, so the
# holder is the process with that number and that start time.
deploy_lock_holder() {
    local entry pid start
    entry="$(cat "$1/.deploy.lock/pid" 2> /dev/null || true)"
    pid="${entry%% *}"
    start="${entry#* }"
    if [[ "$pid" =~ ^[0-9]+$ ]] && [ -n "$start" ] && [ "$(process_start "$pid")" = "$start" ]; then
        echo "$pid"
    fi
}

take_deploy_lock() {
    local holder
    if [ -n "${FERMPLOT_DEPLOY_LOCK_HELD:-}" ]; then
        return 0
    fi
    DEPLOY_LOCK="$1/.deploy.lock"
    if ! mkdir "$DEPLOY_LOCK" 2> /dev/null; then
        if [ ! -s "$DEPLOY_LOCK/pid" ]; then
            # A run writes the file right after it makes the directory.
            sleep 2
        fi
        holder="$(deploy_lock_holder "$1")"
        if [ -n "$holder" ]; then
            echo "$2: process $holder holds $DEPLOY_LOCK, so a deploy, an undo or a slot swap is running; nothing was changed. If process $holder is none of these, remove the lock with: rm -r $DEPLOY_LOCK" >&2
            return 1
        fi
        echo "Taking $DEPLOY_LOCK over: the process that held it is gone."
    fi
    if ! echo "$$ $(process_start $$)" > "$DEPLOY_LOCK/pid"; then
        echo "$2: cannot write $DEPLOY_LOCK/pid, so another user made the lock; nothing was changed. If no deploy, undo or slot swap runs, remove it with: sudo rm -r $DEPLOY_LOCK" >&2
        return 1
    fi
    export FERMPLOT_DEPLOY_LOCK_HELD=1
    DEPLOY_LOCK_TAKEN=1
}

release_deploy_lock() {
    if [ -n "$DEPLOY_LOCK_TAKEN" ]; then
        rm -f "${DEPLOY_LOCK:?}/pid"
        rmdir "${DEPLOY_LOCK:?}"
        DEPLOY_LOCK_TAKEN=""
    fi
}
