"""Tests for scripts/ops/alpha-slot.sh against a stub box."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    SLOT_SCRIPT,
    calls,
    hold_lock,
    image_tag,
    registry_digest,
    run_script,
    set_revisions,
    slot,
    stub_host,
    stub_slot,
)

pytestmark = pytest.mark.tooling

PREVIOUS = "20261118T120000Z"


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A box after a swap: the live root at generation 1 and one previous slot."""
    host = stub_host(tmp_path)
    data = host / "data"
    for root in (data, data / "prev" / PREVIOUS):
        (root / "pgdata").mkdir(parents=True)
        (root / "pgdata" / "PG_VERSION").write_text("16\n")
        (root / "data-generation").write_text("1\n")
    (host / "deploy" / ".env.next").write_text("IMAGE_TAG=sha-next\n")
    return host


def _finish(host: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run_script(host, SLOT_SCRIPT, "finish", *args, FERMPLOT_SUDO="")


@pytest.mark.parametrize("args", [("--yes",), ("--yes", "--backup"), ("--backup", "snap-0a1b")])
def test_finish_without_yes_and_a_backup_deletes_nothing(host: Path, args: tuple[str, ...]):
    completed = _finish(host, *args)

    assert completed.returncode == 1
    assert "finish deletes the newest previous data" in completed.stderr
    assert (host / "data" / "prev" / PREVIOUS / "pgdata" / "PG_VERSION").exists()
    assert (host / "deploy" / ".env.next").exists()
    assert not (host / "home" / "alpha-slot.log").exists()


def test_finish_records_the_backup_then_deletes_the_previous_slot(host: Path):
    completed = _finish(host, "--yes", "--backup", "snap-0a1b2c3d")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert not (host / "data" / "prev" / PREVIOUS).exists()
    assert not (host / "deploy" / ".env.next").exists()
    log = (host / "home" / "alpha-slot.log").read_text()
    assert f"finish: deleting {host / 'data' / 'prev' / PREVIOUS}; backup snap-0a1b2c3d" in log


def test_finish_refuses_a_live_lock_without_deleting_anything(host: Path):
    lock = hold_lock(host, os.getpid())

    completed = _finish(host, "--yes", "--backup", "snap-0a1b2c3d")

    assert completed.returncode == 1
    assert f"process {os.getpid()} holds {lock}" in completed.stderr
    assert (host / "data" / "prev" / PREVIOUS / "pgdata" / "PG_VERSION").read_text() == "16\n"
    assert (host / "deploy" / ".env.next").read_text() == "IMAGE_TAG=sha-next\n"
    assert not (host / "home" / "alpha-slot.log").exists()
    assert calls(host) == []


@pytest.fixture
def slot_host(tmp_path: Path) -> Path:
    """A box at one revision whose slot is ready for a swap."""
    host = stub_slot(stub_host(tmp_path))
    set_revisions(host, head="rev_01", current="rev_01")
    return host


def _previous(host: Path) -> Path:
    [previous] = (host / "data" / "prev").iterdir()
    return previous


def test_a_swap_records_the_live_tag_and_the_digest_of_its_image(slot_host: Path):
    completed = slot(slot_host, "swap")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    previous = _previous(slot_host)
    assert (previous / "image-tag").read_text() == "sha-live\n"
    assert (previous / "image-digests").read_text() == f"{registry_digest('sha-live')}\n"


def test_a_rollback_points_the_tag_back_at_the_recorded_digest_before_it_starts(
    slot_host: Path,
):
    assert slot(slot_host, "swap").returncode == 0
    (slot_host / "state" / "digest-sha-live").write_text("sha256:" + "f" * 64 + "\n")
    (slot_host / "state" / "calls").write_text("")

    completed = slot(slot_host, "rollback")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert image_tag(slot_host) == "sha-live"
    recorded = registry_digest("sha-live")
    pin = f"tag {recorded} ghcr.io/sophieships/fermplot/backend:sha-live"
    assert calls(slot_host).index(pin) < calls(slot_host).index("up -d --wait --remove-orphans")
    assert not any(call.startswith("pull") for call in calls(slot_host))
    assert not any((slot_host / "data" / "prev").iterdir())


@pytest.mark.parametrize("failure", ["deploy", "health"])
def test_failed_rollback_keeps_its_slot_for_the_next_rollback(slot_host: Path, failure: str):
    clock = slot_host / "bin" / "date"
    clock.write_text("#!/usr/bin/env bash\necho 20261119T120000Z\n")
    clock.chmod(0o755)
    assert slot(slot_host, "swap").returncode == 0
    previous = _previous(slot_host)
    older = previous.with_name(PREVIOUS)
    (older / "pgdata").mkdir(parents=True)
    (older / "pgdata" / "PG_VERSION").write_text("older\n")
    (older / "image-tag").write_text("sha-older\n")

    shell_env = slot_host / "fail-health"
    shell_env.write_text("curl() { printf 503; }\nsleep() { SECONDS=$((SECONDS + 120)); }\n")
    if failure == "deploy":
        (slot_host / "state" / "crash-up").touch()
    stopped = run_script(
        slot_host,
        SLOT_SCRIPT,
        "rollback",
        FERMPLOT_SUDO="",
        ALPHA_SLOT_DETACHED="1",
        BASH_ENV=str(shell_env) if failure == "health" else "",
    )

    assert stopped.returncode == 1
    assert (previous / "image-tag").is_file()
    assert (previous / "image-tag").read_text() == "sha-live\n"
    assert "run alpha-slot.sh rollback again" in stopped.stderr

    resumed = slot(slot_host, "rollback")

    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert image_tag(slot_host) == "sha-live"
    assert (slot_host / "data" / "pgdata" / "PG_VERSION").read_text() == "live\n"
    assert (older / "pgdata" / "PG_VERSION").read_text() == "older\n"
    assert not previous.exists()


def test_a_rollback_refuses_a_recorded_digest_that_is_not_on_the_box(slot_host: Path):
    assert slot(slot_host, "swap").returncode == 0
    (slot_host / "state" / "pruned").write_text(f"{registry_digest('sha-live')}\n")
    (slot_host / "state" / "calls").write_text("")

    completed = slot(slot_host, "rollback")

    assert completed.returncode == 1
    assert registry_digest("sha-live") in completed.stderr
    assert "not on the box" in completed.stderr
    assert calls(slot_host) == []
    assert image_tag(slot_host) == "sha-next"
    assert (_previous(slot_host) / "image-digests").exists()


def test_a_rollback_to_a_previous_slot_without_digests_deploys_its_tag(slot_host: Path):
    assert slot(slot_host, "swap").returncode == 0
    (_previous(slot_host) / "image-digests").unlink()
    (slot_host / "state" / "calls").write_text("")

    completed = slot(slot_host, "rollback")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "records no image digests" in completed.stdout
    assert image_tag(slot_host) == "sha-live"
    assert not any(call.startswith(("tag", "pull")) for call in calls(slot_host))
