#!/usr/bin/env bash
# Run a command on the box detached from the terminal, so a dropped ssh session does not
# stop it halfway:
#   detached.sh <name> <command> [argument...]
# The output goes to ~/<name>.log and the exit status to ~/<name>.log.exit. The terminal
# follows the log and exits with the command's status.

set -euo pipefail

if [ "$#" -lt 2 ] || ! [[ "$1" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "usage: detached.sh <name> <command> [argument...]" >&2
    exit 1
fi
log="$HOME/$1.log"
status="$log.exit"
shift
if [ -e "$log" ]; then
    echo "detached: $log exists; choose another name" >&2
    exit 1
fi

: > "$log"
echo "Running detached; if this session drops, follow it with: tail -f $log"
# shellcheck disable=SC2016
FERMPLOT_DETACHED=1 setsid nohup bash -c 'status="$1"; shift; "$@"; echo $? > "$status"' detached "$status" "$@" \
    >> "$log" 2>&1 < /dev/null &
tail -n +1 -f "$log" &
tail_pid=$!
while [ ! -e "$status" ]; do
    sleep 1
done
sleep 1
kill "$tail_pid" 2> /dev/null || true
exit "$(cat "$status")"
