"""Tests for scripts/ops/deploy.sh against a stub ``docker`` that records each call."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

DEPLOY_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "deploy.sh"
UPGRADE = "run alembic upgrade head"
STACK = ["backend", "db", "frontend", "nginx", "worker"]

STUB_DOCKER = r"""#!/usr/bin/env bash
set -euo pipefail
state="$STUB_STATE"
shift
while [ "$#" -gt 0 ]; do
    case "$1" in
        --env-file|-f) shift 2 ;;
        *) break ;;
    esac
done
command="$1"
shift
case "$command" in
    pull)
        echo "pull" >> "$state/calls" ;;
    run)
        while [ "$1" != "-m" ]; do shift; done
        shift
        echo "run $*" >> "$state/calls"
        case "$2" in
            heads) echo "$(cat "$state/head") (head)" ;;
            current)
                echo "INFO  [alembic.runtime.migration] Context impl PostgresqlImpl." >&2
                if [ -s "$state/current" ]; then echo "$(cat "$state/current") (head)"; fi ;;
            upgrade)
                if [ -e "$state/crash-upgrade" ]; then rm "$state/crash-upgrade"; exit 1; fi
                cp "$state/running" "$state/running-at-upgrade"
                if [ ! -e "$state/upgrade-stalls" ]; then cp "$state/head" "$state/current"; fi ;;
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


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A deploy directory and a stub ``docker`` whose state starts with the whole stack running."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB_DOCKER)
    docker.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    (state / "running").write_text("\n".join(STACK) + "\n")
    (state / "calls").write_text("")
    (tmp_path / "deploy").mkdir()
    return tmp_path


def _set_revisions(host: Path, *, head: str, current: str) -> None:
    (host / "state" / "head").write_text(head)
    (host / "state" / "current").write_text(current)


def _deploy(host: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(DEPLOY_SCRIPT)],
        env={
            **os.environ,
            "PATH": f"{host / 'bin'}:{os.environ['PATH']}",
            "FERMPLOT_DEPLOY_DIR": str(host / "deploy"),
            "STUB_STATE": str(host / "state"),
            **environment,
        },
        capture_output=True,
        text=True,
        check=False,
    )


def _calls(host: Path) -> list[str]:
    return (host / "state" / "calls").read_text().splitlines()


def _running(host: Path) -> list[str]:
    return sorted((host / "state" / "running").read_text().split())


def _current(host: Path) -> str:
    return (host / "state" / "current").read_text()


def test_matching_head_deploys_with_a_single_up(host: Path):
    _set_revisions(host, head="rev_01", current="rev_01")

    completed = _deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert _calls(host) == ["pull", "run alembic heads", "run alembic current", "up -d --remove-orphans"]


def test_pending_revision_drains_writers_then_migrates_once_before_restart(host: Path):
    _set_revisions(host, head="rev_02", current="rev_01")

    completed = _deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert _calls(host) == [
        "pull",
        "run alembic heads",
        "run alembic current",
        "stop backend worker",
        "up --no-start --no-recreate --remove-orphans",
        "ps --status running --services backend worker",
        UPGRADE,
        "run alembic current",
        "up -d --remove-orphans",
    ]
    assert "alembic current: rev_02" in completed.stdout
    assert _current(host) == "rev_02"
    assert _running(host) == STACK


def test_a_service_the_release_dropped_is_stopped_before_the_migration(host: Path):
    _set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "running").write_text("\n".join([*STACK, "retired"]) + "\n")

    completed = _deploy(host)

    assert completed.returncode == 0, completed.stderr
    at_upgrade = (host / "state" / "running-at-upgrade").read_text().split()
    assert sorted(at_upgrade) == ["db", "frontend", "nginx"]
    assert _running(host) == STACK


def test_writer_still_running_refuses_the_migration(host: Path):
    _set_revisions(host, head="rev_02", current="rev_01")

    completed = _deploy(host, STUB_STUCK="worker")

    assert completed.returncode == 1
    assert "Refusing to migrate while running: worker" in completed.stderr
    assert UPGRADE not in _calls(host)
    assert "up -d --remove-orphans" not in _calls(host)
    assert _current(host) == "rev_01"


def test_stamp_short_of_the_head_keeps_writers_stopped(host: Path):
    _set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "upgrade-stalls").touch()

    completed = _deploy(host)

    assert completed.returncode == 1
    assert "alembic current rev_01 is not the image head rev_02" in completed.stderr
    assert "up -d --remove-orphans" not in _calls(host)
    assert _running(host) == ["db", "frontend", "nginx"]


def test_empty_database_takes_the_drained_path(host: Path):
    _set_revisions(host, head="rev_01", current="")
    (host / "state" / "running").write_text("")

    completed = _deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert _calls(host).count(UPGRADE) == 1
    assert _current(host) == "rev_01"
    assert _running(host) == STACK


@pytest.mark.parametrize(
    ("crash_marker", "rerun_upgrades"),
    [("crash-upgrade", 1), ("crash-up", 0)],
)
def test_rerun_after_a_crash_reaches_the_uninterrupted_end_state(
    host: Path,
    crash_marker: str,
    rerun_upgrades: int,
):
    _set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / crash_marker).touch()

    crashed = _deploy(host)
    calls_before_rerun = len(_calls(host))
    rerun = _deploy(host)

    assert crashed.returncode != 0
    assert rerun.returncode == 0, rerun.stderr
    assert _calls(host)[calls_before_rerun:].count(UPGRADE) == rerun_upgrades
    assert _current(host) == "rev_02"
    assert _running(host) == STACK
