"""Tests for scripts/ops/alpha-slot.sh finish against a stub box."""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from tests.ops_host_fixtures import run_script, SLOT_SCRIPT, stub_host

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
