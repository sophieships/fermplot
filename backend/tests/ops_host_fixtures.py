"""A stub box for the scripts in scripts/ops: stub commands that record each call."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

OPS = Path(__file__).resolve().parents[2] / "scripts" / "ops"
DEPLOY_SCRIPT = OPS / "deploy.sh"
UNDO_SCRIPT = OPS / "undo-migration.sh"
SLOT_SCRIPT = OPS / "alpha-slot.sh"
UPGRADE = "run alembic upgrade head"
GENERATION = "run app.core.data_generation"
STACK = ["backend", "db", "frontend", "nginx", "worker"]
OLD_COPY = "fermplot_premigration_20200101_000000"

STUB_DOCKER = r"""#!/usr/bin/env bash
set -euo pipefail
state="$STUB_STATE"
digest_of() {
    if [ -e "$state/digest-$1" ]; then cat "$state/digest-$1"; return; fi
    printf 'sha256:%s\n' "$(printf '%-64s' "$(printf '%s' "$1" | od -An -tx1 | tr -d ' \n')" | tr ' ' 0)"
}
if [ "$1" = inspect ] && [ "${3:-}" = "{{.State.Health.Status}}" ]; then
    echo "health $4" >> "$state/calls"
    if [ ! -s "$state/db-health" ]; then echo healthy; exit 0; fi
    head -n 1 "$state/db-health"
    rest="$(tail -n +2 "$state/db-health")"
    if [ -n "$rest" ]; then printf '%s\n' "$rest" > "$state/db-health"; fi
    exit 0
fi
if [ "$1" = inspect ]; then
    cat "$state/running-image"
    exit 0
fi
if [ "$1" = tag ]; then
    echo "tag $2 $3" >> "$state/calls"
    echo "${2#*@}" > "$state/digest-${3##*:}"
    exit 0
fi
if [ "$1" = image ]; then
    image="${!#}"
    if [ -e "$state/pruned" ] && grep -qxF "$image" "$state/pruned"; then
        echo "Error: No such image: $image" >&2
        exit 1
    fi
    if [ "${3:-}" = --format ]; then echo "${image%:*}@$(digest_of "${image##*:}")"; fi
    exit 0
fi
shift
env_file=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --env-file) env_file="$2"; shift 2 ;;
        -f) shift 2 ;;
        *) break ;;
    esac
done
tag="${IMAGE_TAG:-$(sed -n 's/^IMAGE_TAG=//p' "$env_file" | tail -n 1)}"
head="$state/head"
if [ -e "$state/head-$tag" ]; then head="$state/head-$tag"; fi
command="$1"
shift
case "$command" in
    pull)
        echo "pull${1:+ $1}" >> "$state/calls" ;;
    config)
        echo "ghcr.io/sophieships/fermplot-backend:$tag" ;;
    restart)
        echo "restart $*" >> "$state/calls" ;;
    run)
        while [ "$1" != "-m" ]; do shift; done
        shift
        echo "run $*" >> "$state/calls"
        if [ "$1" = "app.core.data_generation" ]; then
            if [ -e "$state/generation" ]; then cat "$state/generation"; exit 0; fi
            echo "/app/.venv/bin/python: No module named app.core.data_generation" >&2
            exit 1
        fi
        case "$2" in
            heads) echo "$(cat "$head") (head)" ;;
            current)
                echo "INFO  [alembic.runtime.migration] Context impl PostgresqlImpl." >&2
                if [[ "$(cat "$state/current")" > "$(cat "$head")" ]]; then
                    echo "RuntimeError: Database is stamped with a revision this checkout does not know" >&2
                    exit 1
                fi
                if [ -s "$state/current" ]; then echo "$(cat "$state/current") (head)"; fi ;;
            upgrade)
                if [ -e "$state/crash-upgrade" ]; then rm "$state/crash-upgrade"; exit 1; fi
                cp "$state/running" "$state/running-at-upgrade"
                if [ ! -e "$state/upgrade-stalls" ]; then cp "$head" "$state/current"; fi ;;
        esac ;;
    exec)
        statement="${!#}"
        case "$statement" in
            *pg_database_size*) cat "$state/database-size" ;;
            *shobj_description*)
                name="$(sed "s/.*datname = '\([^']*\)'.*/\1/" <<< "$statement")"
                cat "$state/note-$name" ;;
            *starts_with*)
                prefix="$(sed "s/.*starts_with(datname, '\([^']*\)').*/\1/" <<< "$statement")"
                grep "^$prefix" "$state/databases" | sort || true ;;
            *pg_terminate_backend*) ;;
            app.core.data_generation)
                if [ -e "$state/generation" ]; then cat "$state/generation"; exit 0; fi
                echo "/app/.venv/bin/python: No module named app.core.data_generation" >&2
                exit 1 ;;
            *"CREATE DATABASE"*)
                if [ -e "$state/crash-copy" ]; then exit 1; fi
                name="$(awk '{ print $3 }' <<< "$statement")"
                echo "copy $name" >> "$state/calls"
                cp "$state/running" "$state/running-at-copy"
                echo "$name" >> "$state/databases" ;;
            *"ALTER DATABASE"*)
                failed="$(awk '{ print $6 }' <<< "$statement" | tr -d ';')"
                copy="$(awk '{ print $9 }' <<< "$statement")"
                sed "s/.* from=\([^ ]*\) .*/\1/" "$state/note-$copy" > "$state/current"
                rm "$state/note-$copy"
                grep -vx "$copy" "$state/databases" > "$state/databases.next"
                echo "$failed" >> "$state/databases.next"
                mv "$state/databases.next" "$state/databases" ;;
            *"COMMENT ON DATABASE"*)
                name="$(awk '{ print $4 }' <<< "$statement")"
                sed "s/.* IS '\(.*\)'/\1/" <<< "$statement" > "$state/note-$name" ;;
            *"DROP DATABASE"*)
                name="$(awk '{ print $3 }' <<< "$statement")"
                grep -vx "$name" "$state/databases" > "$state/databases.next"
                mv "$state/databases.next" "$state/databases" ;;
            *alembic_version*) cat "$state/current" ;;
        esac ;;
    stop)
        echo "stop $*" >> "$state/calls"
        for service in "$@"; do
            if [ "$service" != "${STUB_STUCK:-}" ]; then
                grep -vx "$service" "$state/running" > "$state/running.next" || true
                mv "$state/running.next" "$state/running"
            fi
        done ;;
    ps)
        echo "ps $*" >> "$state/calls"
        shift 3
        for service in "$@"; do grep -x "$service" "$state/running" || true; done ;;
    up)
        echo "up $*" >> "$state/calls"
        if [ "$1" = "--no-start" ]; then
            grep -x -e backend -e db -e frontend -e nginx -e worker "$state/running" \
                > "$state/running.next" || true
            mv "$state/running.next" "$state/running"
        else
            if [ -e "$state/crash-up" ]; then rm "$state/crash-up"; exit 1; fi
            printf '%s\n' backend db frontend nginx worker > "$state/running"
        fi ;;
esac
"""

STUBS = {
    "docker": STUB_DOCKER,
    "df": 'echo "Filesystem 1024-blocks Used Available Capacity Mounted on"\n'
    'echo "/dev/stub 0 0 $(cat "$STUB_STATE/free-kb") 0% /"\n',
    "setsid": 'exec "$@"\n',
    "ssh": "shift\n"
    'if [ -e "$STUB_STATE/ssh-drops" ] && [[ "$*" == *"detached.sh alpha-deploy-"* ]]; then\n'
    '    name="$(sed -n "s/.*detached\\.sh \\([^ ]*\\) .*/\\1/p" <<< "$*")"\n'
    '    if [ "$(cat "$STUB_STATE/ssh-drops")" = after-the-deploy ]; then bash -c "$*" || true\n'
    '    else : > "$HOME/$name.log"; fi\n'
    "    exit 255\n"
    "fi\n"
    'exec bash -c "$*"\n',
    "curl": 'case "${!#}" in */api/auth/me) printf 401 ;; *) printf 200 ;; esac\n',
    "uv": 'echo smoke >> "$STUB_STATE/calls"\n'
    'result="$(head -n 1 "$STUB_STATE/smoke")"\n'
    'tail -n +2 "$STUB_STATE/smoke" > "$STUB_STATE/smoke.next"\n'
    'mv "$STUB_STATE/smoke.next" "$STUB_STATE/smoke"\n'
    'case "$result" in fail) exit 1 ;; stale-plan) exit 3 ;; esac\n',
}


def stub_host(tmp_path: Path) -> Path:
    """Make a deploy directory and stub commands, with the whole stack running."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        stub = bin_dir / name
        stub.write_text(body if body.startswith("#!") else f"#!/usr/bin/env bash\n{body}")
        stub.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    (state / "running").write_text("\n".join(STACK) + "\n")
    (state / "running-image").write_text("ghcr.io/sophieships/fermplot-backend:sha-old\n")
    (state / "calls").write_text("")
    (state / "databases").write_text("fermplot\n")
    (state / "database-size").write_text(f"{1024 * 1024}\n")
    (state / "free-kb").write_text("4096\n")
    (state / "smoke").write_text("")
    (tmp_path / "home").mkdir()
    (tmp_path / "deploy").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "deploy" / ".env.prod").write_text(
        f"FERMPLOT_DATA_ROOT={tmp_path / 'data'}\nPOSTGRES_DB=fermplot\nPOSTGRES_USER=fermplot\n"
    )
    return tmp_path


def set_revisions(host: Path, *, head: str, current: str) -> None:
    (host / "state" / "head").write_text(head)
    (host / "state" / "current").write_text(current)


def set_db_health(host: Path, *statuses: str) -> None:
    """Make the db report ``statuses`` in turn, keeping the last, and make sleep return at once."""
    (host / "state" / "db-health").write_text("".join(f"{status}\n" for status in statuses))
    sleep = host / "bin" / "sleep"
    sleep.write_text('#!/usr/bin/env bash\necho sleep >> "$STUB_STATE/calls"\n')
    sleep.chmod(0o755)


def run_script(
    host: Path, script: Path, *args: str, **environment: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        env={
            **os.environ,
            "PATH": f"{host / 'bin'}:{os.environ['PATH']}",
            "HOME": str(host / "home"),
            "FERMPLOT_DEPLOY_DIR": str(host / "deploy"),
            "STUB_STATE": str(host / "state"),
            **environment,
        },
        capture_output=True,
        text=True,
        check=False,
    )


def deploy(host: Path, *args: str, **environment: str) -> subprocess.CompletedProcess[str]:
    return run_script(host, DEPLOY_SCRIPT, *args, **environment)


def calls(host: Path) -> list[str]:
    recorded = (host / "state" / "calls").read_text().splitlines()
    return [re.sub(r"_\d{8}_\d{6}$", "_<time>", call) for call in recorded]


def running(host: Path) -> list[str]:
    return sorted((host / "state" / "running").read_text().split())


def current(host: Path) -> str:
    return (host / "state" / "current").read_text().strip()


def databases(host: Path) -> list[str]:
    names = sorted((host / "state" / "databases").read_text().split())
    return [re.sub(r"_\d{8}_\d{6}$", "_<time>", name) for name in names]


def add_copy(host: Path, name: str, note: str) -> None:
    with (host / "state" / "databases").open("a") as listing:
        listing.write(f"{name}\n")
    (host / "state" / f"note-{name}").write_text(f"{note}\n")


def hold_lock(host: Path, pid: int, *, started: str | None = None) -> Path:
    """Leave the deploy lock as a run of process ``pid`` holds it."""
    if started is None:
        started = subprocess.run(
            ["bash", "-c", '. "$0" && process_start "$1"', str(OPS / "deploy-lock.sh"), str(pid)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    lock = host / "deploy" / ".deploy.lock"
    lock.mkdir()
    (lock / "pid").write_text(f"{pid} {started}\n")
    return lock


def image_tag(host: Path) -> str:
    lines = (host / "deploy" / ".env.prod").read_text().splitlines()
    return next(line.removeprefix("IMAGE_TAG=") for line in lines if line.startswith("IMAGE_TAG="))


def registry_digest(tag: str) -> str:
    """The digest the stub box reports for the backend image of ``tag`` unless a test moves it."""
    return f"ghcr.io/sophieships/fermplot-backend@sha256:{tag.encode().hex().ljust(64, '0')}"


def stub_slot(host: Path) -> Path:
    """Give the stub box a slot that holds a checked database of sha-next, ready for a swap."""
    data = host / "data"
    (host / "deploy" / "scripts").mkdir()
    (host / "deploy" / "scripts" / "ops").symlink_to(OPS)
    for root, owner in ((data, "live"), (data / "next", "next")):
        (root / "pgdata").mkdir(parents=True)
        (root / "pgdata" / "PG_VERSION").write_text(f"{owner}\n")
        (root / "data-generation").write_text("1\n")
    env_prod = host / "deploy" / ".env.prod"
    env_prod.write_text(env_prod.read_text() + "IMAGE_TAG=sha-live\n")
    (host / "deploy" / ".env.next").write_text(
        "COMPOSE_PROJECT_NAME=fermplot-next\nCONTAINER_PREFIX=fermplot-next\n"
        f"FERMPLOT_DATA_ROOT={data / 'next'}\nIMAGE_TAG=sha-next\n"
    )
    return host


def slot(host: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run_script(host, SLOT_SCRIPT, *args, FERMPLOT_SUDO="", ALPHA_SLOT_DETACHED="1")
