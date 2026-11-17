"""Tests for the lock that deploy.sh, undo-migration.sh and alpha-slot.sh share."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

from tests.ops_host_fixtures import (
    calls,
    deploy,
    hold_lock,
    image_tag,
    OPS,
    run_script,
    running,
    set_revisions,
    SLOT_SCRIPT,
    STACK,
    stub_host,
)


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box at one revision, with the whole stack running."""
    host = stub_host(tmp_path)
    set_revisions(host, head="rev_01", current="rev_01")
    return host


@pytest.fixture
def slot_host(host: Path) -> Path:
    """A box whose slot holds a checked database of sha-next, ready for a swap."""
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


def _slot(host: Path, command: str) -> subprocess.CompletedProcess[str]:
    return run_script(host, SLOT_SCRIPT, command, FERMPLOT_SUDO="", ALPHA_SLOT_DETACHED="1")


def _live_database(host: Path) -> str:
    return (host / "data" / "pgdata" / "PG_VERSION").read_text().strip()


def test_a_deploy_refuses_while_a_live_process_holds_the_lock(host: Path):
    lock = hold_lock(host, os.getpid())

    held = deploy(host)

    assert held.returncode == 1
    assert f"process {os.getpid()} holds {lock}" in held.stderr
    assert f"rm -r {lock}" in held.stderr
    assert calls(host) == []
    assert lock.exists()


def test_a_holder_that_another_user_owns_still_holds_the_lock(host: Path):
    hold_lock(host, 1)

    held = deploy(host)

    assert held.returncode == 1
    assert "process 1 holds" in held.stderr
    assert calls(host) == []


def test_a_lock_whose_process_ended_is_taken_over_and_released(host: Path):
    ended = subprocess.Popen(["true"])
    ended.wait()
    lock = hold_lock(host, ended.pid, started="Mon Nov 16 12:00:00 2026")

    taken_over = deploy(host)

    assert taken_over.returncode == 0, taken_over.stderr
    assert running(host) == STACK
    assert not lock.exists()


def test_a_later_process_with_the_number_of_the_holder_does_not_hold_the_lock(host: Path):
    lock = hold_lock(host, os.getpid(), started="a start time of another process")

    taken_over = deploy(host)

    assert taken_over.returncode == 0, taken_over.stderr
    assert running(host) == STACK
    assert not lock.exists()


def test_a_lock_without_a_process_is_taken_over(host: Path):
    lock = host / "deploy" / ".deploy.lock"
    lock.mkdir()

    taken_over = deploy(host)

    assert taken_over.returncode == 0, taken_over.stderr
    assert not lock.exists()


def test_a_swap_holds_the_lock_for_the_deploy_that_starts_the_new_stack(slot_host: Path):
    completed = _slot(slot_host, "swap")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _live_database(slot_host) == "next"
    assert image_tag(slot_host) == "sha-next"
    assert "up -d --remove-orphans" in calls(slot_host)
    assert not (slot_host / "deploy" / ".deploy.lock").exists()


@pytest.mark.parametrize("command", ["swap", "rollback"])
def test_a_swap_or_rollback_refuses_a_held_lock_before_live_stops(slot_host: Path, command: str):
    if command == "rollback":
        assert _slot(slot_host, "swap").returncode == 0
        (slot_host / "state" / "calls").write_text("")
    database = _live_database(slot_host)
    tag = image_tag(slot_host)
    hold_lock(slot_host, os.getpid())

    completed = _slot(slot_host, command)

    assert completed.returncode == 1
    assert f"process {os.getpid()} holds" in completed.stderr
    assert "run alpha-slot.sh rollback" not in completed.stderr
    assert [call for call in calls(slot_host) if call.startswith("stop")] == []
    assert _live_database(slot_host) == database
    assert image_tag(slot_host) == tag


def test_a_rollback_takes_a_stale_lock_over_and_puts_the_previous_stack_back(slot_host: Path):
    assert _slot(slot_host, "swap").returncode == 0
    lock = hold_lock(slot_host, os.getpid(), started="a start time of another process")

    completed = _slot(slot_host, "rollback")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _live_database(slot_host) == "live"
    assert image_tag(slot_host) == "sha-live"
    assert not lock.exists()


def test_a_swap_that_stops_partway_releases_the_lock_and_names_the_rollback(slot_host: Path):
    (slot_host / "state" / "crash-up").write_text("")

    stopped = _slot(slot_host, "swap")

    assert stopped.returncode == 1
    assert "run alpha-slot.sh rollback" in stopped.stderr
    assert not (slot_host / "deploy" / ".deploy.lock").exists()

    back = _slot(slot_host, "rollback")

    assert back.returncode == 0, back.stdout + back.stderr
    assert _live_database(slot_host) == "live"
    assert image_tag(slot_host) == "sha-live"
