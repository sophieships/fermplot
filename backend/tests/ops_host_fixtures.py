"""A stub box for the scripts in scripts/ops: stub commands that record each call."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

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
if [ "$1" = inspect ] && [ "${3:-}" = '{{.State.Status}} {{.RestartCount}} {{.State.StartedAt}}' ]; then
    [ "$4" = worker-id ] || exit 1
    if [ ! -s "$state/worker-status" ]; then echo 'running 0 start'; exit 0; fi
    head -n 1 "$state/worker-status"
    tail -n +2 "$state/worker-status" > "$state/worker-status.next"
    mv "$state/worker-status.next" "$state/worker-status"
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
if [ "$1" = ps ] && [ "$2" = -aq ]; then
    awk '{ print NR }' "$state/containers"
    exit 0
fi
if [ "$1" = container ] && [ "$2" = inspect ]; then
    for id in "${@:5}"; do sed -n "${id}s/^/container /p" "$state/containers"; done
    exit 0
fi
if [ "$1" = info ]; then echo /var/lib/docker; exit 0; fi
if [ "$1" = image ]; then
    case "$2" in
        ls) cat "$state/images"; exit 0 ;;
        rm)
            echo "remove $4" >> "$state/calls"
            if grep -qxF "$4" "$state/remove-fails"; then exit 1; fi
            exit 0 ;;
    esac
    if [ "${4:-}" = '{{.Size}}' ]; then
        for id in "${@:5}"; do cat "$state/size-${id#sha256:}"; done
        exit 0
    fi
    image="${!#}"
    if [ -e "$state/pruned" ] && grep -qxF "$image" "$state/pruned"; then
        echo "Error: No such image: $image" >&2
        exit 1
    fi
    if [ "${3:-}" = --format ]; then echo "${image%:*}@$(digest_of "${image##*:}")"; fi
    exit 0
fi
if [ "$1" = pull ]; then
    echo "pull $2" >> "$state/calls"
    echo "denied: authentication required" >&2
    exit 1
fi
shift
env_file=""
files=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        --env-file) env_file="$2"; shift 2 ;;
        --project-directory) shift 2 ;;
        -f) files+=("$2"); shift 2 ;;
        *) break ;;
    esac
done
base_file="${files[0]:-}"
prod_file="${files[1]:-}"
tag="${IMAGE_TAG:-$(sed -n 's/^IMAGE_TAG=//p' "$env_file" | tail -n 1)}"
head="$state/head"
if [ -e "$state/head-$tag" ]; then head="$state/head-$tag"; fi
command="$1"
shift
printf '%s|%s|%s|%s|%s|%s\n' "$base_file" "$prod_file" "$command $*" \
    "$(sed -n '1p' docker-compose.prod.yml 2> /dev/null || true)" \
    "$(sed -n '1p' "$prod_file" 2> /dev/null || true)" "${files[*]:2}" >> "$state/compose-calls"
repo=ghcr.io/sophieships/fermplot/backend
if [ -f "$prod_file" ]; then
    repo="$(sed -n 's/^ *image: \([^:]*\):.*/\1/p' "$prod_file")"
fi
case "$command" in
    pull)
        echo "pull${1:+ $1}" >> "$state/calls"
        if [ -e "$state/unpublished" ] && grep -qxF "$repo:$tag" "$state/unpublished"; then
            echo "manifest unknown: $repo:$tag" >&2
            exit 1
        fi ;;
    config)
        echo "$repo:$tag" ;;
    restart)
        echo "restart $*" >> "$state/calls" ;;
    run)
        if [ -e "$state/db-needs-recreate" ] && [[ " $* " != *" --no-deps "* ]]; then
            echo "stop db" >> "$state/calls"
        fi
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
        if [ "$*" = '--all --quiet worker' ]; then echo worker-id; exit 0; fi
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
    "df": "volume=free-kb\n"
    'if [ "${!#}" = /var/lib/docker ]; then volume=docker-free-kb; fi\n'
    'echo "Filesystem 1024-blocks Used Available Capacity Mounted on"\n'
    'echo "/dev/stub 0 0 $(cat "$STUB_STATE/$volume") 0% /"\n',
    "setsid": 'exec "$@"\n',
    "sleep": 'if [ "$*" = 30 ]; then echo "sleep 30" >> "$STUB_STATE/calls"; exit 0; fi\n'
    # The polled deploys end within a second. A quarter still lets tail print the log's end.
    "exec /bin/sleep 0.25\n",
    "ssh": "shift\n"
    'if [[ "$*" == *"detached.sh alpha-deploy-"* ]]; then\n'
    '    if [ -d "$STUB_STATE/lock-before-detached" ]; then\n'
    '        cp "$FERMPLOT_DEPLOY_DIR/docker-compose.prod.yml" "$STUB_STATE/compose-before-detached"\n'
    '        mv "$STUB_STATE/lock-before-detached" "$FERMPLOT_DEPLOY_DIR/.deploy.lock"\n'
    "    fi\n"
    '    if [ -f "$STUB_STATE/revision-before-detached" ]; then\n'
    '        mv "$STUB_STATE/revision-before-detached" "$STUB_STATE/current"\n'
    "    fi\n"
    "fi\n"
    'if [ -e "$STUB_STATE/ssh-drops" ] && [[ "$*" == *"detached.sh alpha-deploy-"* ]]; then\n'
    '    name="$(sed -n "s/.*detached\\.sh \\([^ ]*\\) .*/\\1/p" <<< "$*")"\n'
    '    if [ "$(cat "$STUB_STATE/ssh-drops")" = after-the-deploy ]; then bash -c "$*" || true\n'
    '    else : > "$HOME/$name.log"; fi\n'
    "    exit 255\n"
    "fi\n"
    'exec bash -c "$*"\n',
    "curl": 'case "${!#}" in */api/auth/me) printf 401 ;; *) printf 200 ;; esac\n',
    "uv": 'echo smoke >> "$STUB_STATE/calls"\n'
    'cp "$FERMPLOT_DEPLOY_DIR/docker-compose.prod.yml" "$STUB_STATE/compose-at-smoke"\n'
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
    for name in ("images", "containers", "remove-fails", "calls", "compose-calls", "smoke"):
        (state / name).touch()
    (state / "running").write_text("\n".join(STACK) + "\n")
    (state / "running-image").write_text("ghcr.io/sophieships/fermplot/backend:sha-old\n")
    (state / "databases").write_text("fermplot\n")
    (state / "database-size").write_text(f"{1024 * 1024}\n")
    (state / "free-kb").write_text("4096\n")
    (state / "docker-free-kb").write_text("7759462\n")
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


def add_image(
    host: Path,
    ref: str,
    created_at: str,
    *,
    digest: str = "<none>",
    size_mb: int = 1,
) -> str:
    state = host / "state"
    repo, tag = ref.rsplit(":", 1)
    image_id = f"{len(list(state.glob('size-*'))) + 1:064x}"
    with (state / "images").open("a") as images:
        images.write(f"{repo} {tag} sha256:{image_id} {digest} {created_at} +0000 UTC\n")
    (state / f"size-{image_id}").write_text(f"{size_mb * 1024 * 1024}\n")
    return f"sha256:{image_id}"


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
    return f"ghcr.io/sophieships/fermplot/backend@sha256:{tag.encode().hex().ljust(64, '0')}"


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


@dataclass(frozen=True)
class Releases:
    """A checkout on the Mac with two published commits, and the box they deploy to."""

    host: Path
    repo: Path
    live: str
    new: str

    def deploy(self, *args: str, **environment: str) -> subprocess.CompletedProcess[str]:
        """Run alpha-deploy.sh from the checkout against the stub box."""
        return run_script(
            self.host,
            self.repo / "scripts" / "ops" / "alpha-deploy.sh",
            *args,
            FERMPLOT_ALPHA_DEPLOY_DIR=str(self.host / "deploy"),
            FERMPLOT_ALPHA_DEPLOY_LOG=str(self.host / "log" / "alpha-deploys.log"),
            FERMPLOT_ALPHA_URL="http://alpha.test",
            **environment,
        )

    def log(self) -> list[str]:
        """Return the deploy log's lines without their timestamps."""
        log = self.host / "log" / "alpha-deploys.log"
        if not log.exists():
            return []
        return [line.split(" ", 1)[1] for line in log.read_text().splitlines()]

    def entry(
        self, kind: str, smoke: str, rolled_back: str, *, to: str = "", to_images: str = ""
    ) -> str:
        """The log line of a deploy from the live tag to ``to``, the new tag by default."""
        to = to or self.new
        return (
            f"from={self.live} from_images={registry_digest(self.live)} "
            f"to={to} to_images={to_images or registry_digest(to)} "
            f"kind={kind} smoke={smoke} rolled_back={rolled_back}"
        )

    def box_compose(self) -> str:
        """Return the release named by the compose file on the box."""
        compose = (self.host / "deploy" / "docker-compose.prod.yml").read_text()
        return compose.splitlines()[0].removeprefix("name: ")


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def commit_release(
    repo: Path, release: str, image: str = "ghcr.io/sophieships/fermplot/backend"
) -> str:
    (repo / "docker-compose.prod.yml").write_text(
        f"name: {release}\nservices:\n  backend:\n    image: {image}:${{IMAGE_TAG:-latest}}\n"
    )
    (repo / "docker" / "nginx" / "nginx.conf.template").write_text(f"{release}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-gpg-sign", "-m", release)
    return "sha-" + _git(repo, "rev-parse", "--short=9", "HEAD")


def build_releases(root: Path) -> Releases:
    """Publish two commits of the deploy files and leave the first one live on the box."""
    host = stub_host(root)
    repo = host / "mac"
    (repo / "scripts" / "ops").mkdir(parents=True)
    (repo / "docker" / "nginx").mkdir(parents=True)
    (repo / "backend").mkdir()
    (repo / "backend" / "pyproject.toml").write_text("")
    (repo / "docker-compose.base.yml").write_text("")
    for name in (
        "alpha-deploy.sh",
        "deploy.sh",
        "deploy-lock.sh",
        "stale-images.sh",
        "detached.sh",
        "undo-migration.sh",
    ):
        shutil.copy(OPS / name, repo / "scripts" / "ops" / name)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    live = commit_release(repo, "live")
    shutil.copytree(repo / "scripts", host / "deploy" / "scripts")
    shutil.copytree(repo / "docker", host / "deploy" / "docker")
    shutil.copy(repo / "docker-compose.base.yml", host / "deploy")
    shutil.copy(repo / "docker-compose.prod.yml", host / "deploy")
    new = commit_release(repo, "new")
    set_revisions(host, head="rev_01", current="rev_01")
    (host / "state" / "running-image").write_text(f"ghcr.io/sophieships/fermplot/backend:{live}\n")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write(f"IMAGE_TAG={live}\n")
    return Releases(host=host, repo=repo, live=live, new=new)


_SEEDS: dict[str, tuple[Releases, str]] = {}


def _tree_digest(root: Path) -> str:
    """Hash every path under ``root`` with its mode and bytes."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        entry = path.lstat()
        digest.update(f"{path.relative_to(root)}\0{entry.st_mode:o}\0".encode())
        if path.is_symlink():
            digest.update(os.readlink(path).encode())
        elif path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def _copy_releases(source: Releases, host: Path) -> Releases:
    shutil.copytree(source.host, host, symlinks=True, dirs_exist_ok=True)
    env_file = host / "deploy" / ".env.prod"
    env_file.write_text(env_file.read_text().replace(str(source.host), str(host)))
    return replace(source, host=host, repo=host / source.repo.relative_to(source.host))


def private_releases(
    name: str,
    build: Callable[[Path], Releases],
    host: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> Releases:
    """Copy the box ``build`` makes once per worker into ``host``."""
    if name not in _SEEDS:
        seed = build(tmp_path_factory.mktemp(f"{name}-seed"))
        _SEEDS[name] = seed, _tree_digest(seed.host)
    return _copy_releases(_SEEDS[name][0], host)


def assert_seeds_unchanged() -> None:
    """Fail when a test wrote to the shared box instead of its own copy."""
    for name, (seed, digest) in _SEEDS.items():
        assert _tree_digest(seed.host) == digest, f"a test changed the shared {name} box"


@pytest.fixture
def releases(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Releases]:
    """Two commits of the deploy files, the first one live on the box."""
    yield private_releases("two-releases", build_releases, tmp_path, tmp_path_factory)
    assert_seeds_unchanged()
