"""Tests for the lock that deploy.sh, undo-migration.sh and alpha-slot.sh share."""

from __future__ import annotations

import os
import subprocess
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    STACK,
    calls,
    deploy,
    hold_lock,
    image_tag,
    running,
    set_revisions,
    slot,
    stub_host,
    stub_slot,
)

pytestmark = pytest.mark.tooling


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box at one revision, with the whole stack running."""
    host = stub_host(tmp_path)
    set_revisions(host, head="rev_01", current="rev_01")
    return host


@pytest.fixture
def slot_host(host: Path) -> Path:
    """A box whose slot holds a checked database of sha-next, ready for a swap."""
    return stub_slot(host)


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


@pytest.mark.parametrize("attempt", range(8))
def test_two_concurrent_takeovers_allow_only_one_deploy(host: Path, attempt: int):
    ended = subprocess.Popen(["true"])
    ended.wait()
    lock = hold_lock(host, ended.pid, started="Mon Nov 16 12:00:00 2026")
    state = host / "state"
    cat = host / "bin" / "cat"
    cat.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1" in */.deploy.lock/pid | ./pid) ;; *) exec /bin/cat "$@" ;; esac\n'
        'entry="$(/bin/cat "$@")" || exit 1\n'
        'touch "$STUB_STATE/read-$STUB_RACER"\n'
        'while [[ ! -e "$STUB_STATE/read-1" || ! -e "$STUB_STATE/read-2" ]]; do\n'
        "    (( SECONDS < 5 )) || exit 1; sleep 0.01\n"
        "done\n"
        'printf "%s\\n" "$entry"\n'
    )
    cat.chmod(0o755)
    docker = host / "bin" / "docker"
    docker.rename(docker.with_name("docker-stub"))
    docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "$*" == *" pull" ]]; then\n'
        '    touch "$STUB_STATE/pull-$STUB_RACER"\n'
        '    while [[ ! -e "$STUB_STATE/proceed" ]]; do\n'
        '        [[ -e "$STUB_STATE/pull-1" && -e "$STUB_STATE/pull-2" ]] && break\n'
        "        (( SECONDS < 5 )) || exit 1; sleep 0.01\n"
        "    done\n"
        "fi\n"
        'exec "$(dirname "$0")/docker-stub" "$@"\n'
    )
    docker.chmod(0o755)

    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = [pool.submit(deploy, host, STUB_RACER=racer) for racer in ("1", "2")]
        done, _ = wait(runs, timeout=6, return_when=FIRST_COMPLETED)
        (state / "proceed").touch()
        assert done
        results = [run.result() for run in runs]

    assert all((state / f"read-{racer}").exists() for racer in (1, 2))
    assert sorted(result.returncode for result in results) == [0, 1], (attempt, results)
    assert calls(host).count("pull") == 1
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
    completed = slot(slot_host, "swap")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _live_database(slot_host) == "next"
    assert image_tag(slot_host) == "sha-next"
    assert "up -d --wait --remove-orphans" in calls(slot_host)
    assert not (slot_host / "deploy" / ".deploy.lock").exists()


@pytest.mark.parametrize("command", ["swap", "rollback"])
def test_a_swap_or_rollback_refuses_a_held_lock_before_live_stops(slot_host: Path, command: str):
    if command == "rollback":
        assert slot(slot_host, "swap").returncode == 0
        (slot_host / "state" / "calls").write_text("")
    database = _live_database(slot_host)
    tag = image_tag(slot_host)
    hold_lock(slot_host, os.getpid())

    completed = slot(slot_host, command)

    assert completed.returncode == 1
    assert f"process {os.getpid()} holds" in completed.stderr
    assert "run alpha-slot.sh rollback" not in completed.stderr
    assert [call for call in calls(slot_host) if call.startswith("stop")] == []
    assert _live_database(slot_host) == database
    assert image_tag(slot_host) == tag


def test_a_rollback_takes_a_stale_lock_over_and_puts_the_previous_stack_back(slot_host: Path):
    assert slot(slot_host, "swap").returncode == 0
    lock = hold_lock(slot_host, os.getpid(), started="a start time of another process")

    completed = slot(slot_host, "rollback")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _live_database(slot_host) == "live"
    assert image_tag(slot_host) == "sha-live"
    assert not lock.exists()


def test_a_swap_that_stops_partway_releases_the_lock_and_names_the_rollback(slot_host: Path):
    (slot_host / "state" / "crash-up").write_text("")

    stopped = slot(slot_host, "swap")

    assert stopped.returncode == 1
    assert "run alpha-slot.sh rollback" in stopped.stderr
    assert not (slot_host / "deploy" / ".deploy.lock").exists()

    back = slot(slot_host, "rollback")

    assert back.returncode == 0, back.stdout + back.stderr
    assert _live_database(slot_host) == "live"
    assert image_tag(slot_host) == "sha-live"
