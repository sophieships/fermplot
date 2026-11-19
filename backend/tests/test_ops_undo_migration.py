"""Tests for scripts/ops/undo-migration.sh against a stub box."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    add_copy,
    calls,
    current,
    databases,
    DEPLOY_SCRIPT,
    hold_lock,
    image_tag,
    run_script,
    running,
    set_revisions,
    STACK,
    stub_host,
    UNDO_SCRIPT,
    UPGRADE,
)


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box whose state starts with the whole stack running."""
    return stub_host(tmp_path)


def _migrated_host(host: Path) -> str:
    """Leave the host as a finished migration from sha-old to sha-new does."""
    set_revisions(host, head="rev_01", current="rev_02")
    copy = "fermplot_premigration_20261116_120000"
    add_copy(host, copy, "image_tag=sha-old from=rev_01 to=rev_02 state=migrated")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-new\n")
    return copy


def test_undo_puts_the_copy_and_its_tag_back_and_keeps_the_migrated_database(host: Path):
    _migrated_host(host)

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert databases(host) == ["fermplot", "fermplot_failed_<time>"]
    assert current(host) == "rev_01"
    assert image_tag(host) == "sha-old"
    assert UPGRADE not in calls(host)
    assert calls(host)[-1] == "up -d --remove-orphans"
    assert running(host) == STACK
    assert "Put fermplot back as it was before the migration, on sha-old" in completed.stdout


def test_undo_without_yes_says_what_it_would_do_and_changes_nothing(host: Path):
    copy = _migrated_host(host)

    completed = run_script(host, UNDO_SCRIPT)

    assert completed.returncode == 1
    assert f"{copy} holds fermplot at rev_01, as sha-old ran it." in completed.stdout
    assert "Results computed after the copy lose their retained inputs" in completed.stdout
    assert "pass --yes" in completed.stderr
    assert calls(host) == []
    assert image_tag(host) == "sha-new"
    assert current(host) == "rev_02"


def test_undo_refuses_when_there_is_no_copy(host: Path):
    set_revisions(host, head="rev_02", current="rev_02")

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 1
    assert "there is no copy of fermplot from before a migration" in completed.stderr
    assert calls(host) == []
    assert running(host) == STACK


def test_undo_refuses_a_database_that_is_still_at_the_revision_of_the_copy(host: Path):
    _migrated_host(host)
    (host / "state" / "current").write_text("rev_01")

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 1
    assert "no migration to undo" in completed.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]


def test_undo_starts_nothing_when_the_old_tag_does_not_match_the_copy(host: Path):
    _migrated_host(host)
    (host / "state" / "head-sha-old").write_text("rev_00")

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 1
    assert "sha-old classifies as 'behind' against the database that was put back" in (
        completed.stdout + completed.stderr
    )
    assert UPGRADE not in calls(host)
    assert "up -d --remove-orphans" not in calls(host)
    assert running(host) == ["db", "frontend", "nginx"]


def test_undo_refuses_a_copy_from_an_earlier_migration(host: Path):
    _migrated_host(host)
    (host / "state" / "current").write_text("rev_03")

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 1
    assert "is not from the newest migration" in completed.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]
    assert image_tag(host) == "sha-new"


def test_undo_puts_back_the_copy_of_a_migration_that_stopped_partway(host: Path):
    set_revisions(host, head="rev_01", current="rev_02")
    add_copy(
        host,
        "fermplot_premigration_20261116_120000",
        "image_tag=sha-old from=rev_01 to=rev_03 state=pending",
    )
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-new\n")

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert current(host) == "rev_01"
    assert image_tag(host) == "sha-old"
    assert running(host) == STACK


def test_a_stop_after_the_rename_says_to_deploy_and_not_to_undo_again(host: Path):
    _migrated_host(host)
    (host / "state" / "crash-up").write_text("")

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 1
    assert "Do not run the undo again." in completed.stdout + completed.stderr
    assert "then run ./scripts/ops/deploy.sh" in completed.stdout + completed.stderr
    assert "run it again" not in completed.stdout + completed.stderr
    assert databases(host) == ["fermplot", "fermplot_failed_<time>"]

    again = run_script(host, DEPLOY_SCRIPT)

    assert again.returncode == 0, again.stdout + again.stderr
    assert image_tag(host) == "sha-old"
    assert running(host) == STACK


def test_undo_waits_for_the_deploy_that_marks_a_copy_whose_run_stopped_after_the_migration(
    host: Path,
):
    copy = _migrated_host(host)
    note = host / "state" / f"note-{copy}"
    note.write_text("image_tag=sha-old from=rev_01 to=rev_02 state=pending\n")

    refused = run_script(host, UNDO_SCRIPT, "--yes")

    assert refused.returncode == 1
    assert "Run ./scripts/ops/deploy.sh first" in refused.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]

    (host / "state" / "head").write_text("rev_02")
    assert run_script(host, DEPLOY_SCRIPT).returncode == 0
    (host / "state" / "head").write_text("rev_01")

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert current(host) == "rev_01"
    assert image_tag(host) == "sha-old"


def test_undo_refuses_while_a_deploy_holds_the_lock(host: Path):
    _migrated_host(host)
    hold_lock(host, os.getpid())

    completed = run_script(host, UNDO_SCRIPT, "--yes")

    assert completed.returncode == 1
    assert f"process {os.getpid()} holds" in completed.stdout + completed.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]
