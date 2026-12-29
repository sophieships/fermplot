"""Tests for scripts/ops/undo-migration.sh against a stub box."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    DEPLOY_SCRIPT,
    STACK,
    UNDO_SCRIPT,
    UPGRADE,
    add_copy,
    calls,
    current,
    databases,
    hold_lock,
    image_tag,
    run_script,
    running,
    set_revisions,
    stub_host,
)

pytestmark = pytest.mark.tooling

PREVIOUS = "sha-abcdef123"


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box whose state starts with the whole stack running."""
    return stub_host(tmp_path)


def _migrated_host(host: Path) -> str:
    """Leave the host as it was after a finished migration."""
    set_revisions(host, head="rev_01", current="rev_02")
    copy = "fermplot_premigration_20261116_120000"
    add_copy(host, copy, f"image_tag={PREVIOUS} from=rev_01 to=rev_02 state=migrated")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-new\n")
    return copy


def _stage_compose(host: Path, commit: str = "abcdef123" + "0" * 31) -> Path:
    staged = host / "staged"
    staged.mkdir(exist_ok=True)
    for name in ("docker-compose.base.yml", "docker-compose.prod.yml"):
        (staged / name).write_text("services: {}\n")
    (staged / ".commit").write_text(f"{commit}\n")
    return staged


def _undo(host: Path):
    return run_script(host, UNDO_SCRIPT, "--yes", FERMPLOT_COMPOSE_DIR=str(_stage_compose(host)))


@pytest.mark.parametrize("stage_other_commit", [False, True], ids=["missing", "wrong-commit"])
def test_undo_refuses_without_compose_files_for_the_copy(host: Path, stage_other_commit: bool):
    _migrated_host(host)
    env = (
        {"FERMPLOT_COMPOSE_DIR": str(_stage_compose(host, "1" * 40))} if stage_other_commit else {}
    )

    completed = run_script(host, UNDO_SCRIPT, "--yes", **env)

    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert "staged Compose files" in completed.stdout + completed.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]
    assert current(host) == "rev_02"
    assert image_tag(host) == "sha-new"
    assert running(host) == STACK


def test_undo_and_its_deploy_use_the_staged_compose_files(host: Path):
    _migrated_host(host)
    staged = _stage_compose(host)

    completed = run_script(host, UNDO_SCRIPT, "--yes", FERMPLOT_COMPOSE_DIR=str(staged))

    assert completed.returncode == 0, completed.stdout + completed.stderr
    compose_calls = (host / "state" / "compose-calls").read_text().splitlines()
    assert any("|stop backend worker|" in call for call in compose_calls)
    assert any("|up -d --wait --remove-orphans|" in call for call in compose_calls)
    assert {tuple(call.split("|")[:2]) for call in compose_calls} == {
        (str(staged / "docker-compose.base.yml"), str(staged / "docker-compose.prod.yml"))
    }


@pytest.mark.parametrize(
    "settled", ["exited 0 start", "running 1 start"], ids=["exited", "restarted"]
)
def test_an_undo_fails_if_the_worker_exits_or_restarts_while_settling(host: Path, settled: str):
    _migrated_host(host)
    (host / "state" / "worker-status").write_text(f"running 0 start\n{settled}\n")

    completed = _undo(host)

    assert completed.returncode == 1, completed.stdout + completed.stderr
    output = completed.stdout + completed.stderr
    assert output.index("/api/auth/me 401") < output.index("worker did not stay running")
    assert "sleep 30" in calls(host)
    assert "fermplot is the copy now" in output
    assert "Do not run the undo again." in output
    assert databases(host) == ["fermplot", "fermplot_failed_<time>"]
    assert current(host) == "rev_01"
    assert image_tag(host) == PREVIOUS


def test_an_undo_fails_if_the_worker_already_restarted_before_settling(host: Path):
    _migrated_host(host)
    (host / "state" / "worker-status").write_text("running 1 start\nrunning 1 start\n")

    completed = _undo(host)

    assert completed.returncode == 1, completed.stdout + completed.stderr
    output = completed.stdout + completed.stderr
    assert "worker did not stay running" in output
    assert "fermplot is the copy now" in output
    assert "Do not run the undo again." in output
    assert "sleep 30" not in calls(host)
    assert databases(host) == ["fermplot", "fermplot_failed_<time>"]


def test_undo_puts_the_copy_and_its_tag_back_and_keeps_the_migrated_database(host: Path):
    _migrated_host(host)

    completed = _undo(host)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert databases(host) == ["fermplot", "fermplot_failed_<time>"]
    assert current(host) == "rev_01"
    assert image_tag(host) == PREVIOUS
    assert UPGRADE not in calls(host)
    assert calls(host)[-2:] == ["up -d --wait --remove-orphans", "sleep 30"]
    assert running(host) == STACK
    assert f"Put fermplot back as it was before the migration, on {PREVIOUS}" in completed.stdout


def test_undo_without_yes_says_what_it_would_do_and_changes_nothing(host: Path):
    copy = _migrated_host(host)

    completed = run_script(host, UNDO_SCRIPT)

    assert completed.returncode == 1
    assert f"{copy} holds fermplot at rev_01, as {PREVIOUS} ran it." in completed.stdout
    assert "Results computed after the copy lose their retained inputs" in completed.stdout
    assert f"scripts/ops/alpha-deploy.sh --undo --allow-migration {PREVIOUS}" in completed.stdout
    assert calls(host) == []
    assert image_tag(host) == "sha-new"
    assert current(host) == "rev_02"


def test_undo_refuses_when_there_is_no_copy(host: Path):
    set_revisions(host, head="rev_02", current="rev_02")

    completed = _undo(host)

    assert completed.returncode == 1
    assert "there is no copy of fermplot from before a migration" in completed.stderr
    assert calls(host) == []
    assert running(host) == STACK


def test_undo_refuses_a_database_that_is_still_at_the_revision_of_the_copy(host: Path):
    _migrated_host(host)
    (host / "state" / "current").write_text("rev_01")

    completed = _undo(host)

    assert completed.returncode == 1
    assert "no migration to undo" in completed.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]


def test_undo_starts_nothing_when_the_old_tag_does_not_match_the_copy(host: Path):
    _migrated_host(host)
    (host / "state" / f"head-{PREVIOUS}").write_text("rev_00")

    completed = _undo(host)

    assert completed.returncode == 1
    output = completed.stdout + completed.stderr
    assert f"{PREVIOUS} classifies as 'behind' against the database that was put back" in output
    failed = next(
        name
        for name in (host / "state" / "databases").read_text().splitlines()
        if name.startswith("fermplot_failed_")
    )
    assert "fermplot is the copy now" in output
    assert f"{failed} holds the migrated database from sha-new" in output
    assert "Nothing was started." in output
    assert "Read the newest box log and ask Sophie before doing anything else." in output
    assert "FERMPLOT_COMPOSE_DIR=" not in output
    assert UPGRADE not in calls(host)
    assert "up -d --wait --remove-orphans" not in calls(host)
    assert running(host) == ["db", "frontend", "nginx"]


def test_undo_refuses_a_copy_from_an_earlier_migration(host: Path):
    _migrated_host(host)
    (host / "state" / "current").write_text("rev_03")

    completed = _undo(host)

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
        f"image_tag={PREVIOUS} from=rev_01 to=rev_03 state=pending",
    )
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-new\n")

    completed = _undo(host)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert current(host) == "rev_01"
    assert image_tag(host) == PREVIOUS
    assert running(host) == STACK


def test_a_stop_after_the_rename_says_to_deploy_and_not_to_undo_again(host: Path):
    _migrated_host(host)
    staged = _stage_compose(host)
    (host / "state" / "crash-up").write_text("")

    completed = run_script(host, UNDO_SCRIPT, "--yes", FERMPLOT_COMPOSE_DIR=str(staged))

    assert completed.returncode == 1
    output = completed.stdout + completed.stderr
    assert "Do not run the undo again." in output
    advice = output[output.index("Do not run the undo again.") :]
    assert advice.index(f"set IMAGE_TAG={PREVIOUS}") < advice.index("deploy.sh")
    assert f"FERMPLOT_COMPOSE_DIR={staged}" in advice
    assert "run it again" not in output
    assert databases(host) == ["fermplot", "fermplot_failed_<time>"]

    again = run_script(host, DEPLOY_SCRIPT, FERMPLOT_COMPOSE_DIR=str(staged))

    assert again.returncode == 0, again.stdout + again.stderr
    assert image_tag(host) == PREVIOUS
    assert running(host) == STACK


def test_undo_waits_for_the_deploy_that_marks_a_copy_whose_run_stopped_after_the_migration(
    host: Path,
):
    copy = _migrated_host(host)
    note = host / "state" / f"note-{copy}"
    note.write_text(f"image_tag={PREVIOUS} from=rev_01 to=rev_02 state=pending\n")

    refused = _undo(host)

    assert refused.returncode == 1
    assert "Run ./scripts/ops/deploy.sh first" in refused.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]

    (host / "state" / "head").write_text("rev_02")
    assert run_script(host, DEPLOY_SCRIPT).returncode == 0
    (host / "state" / "head").write_text("rev_01")

    completed = _undo(host)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert current(host) == "rev_01"
    assert image_tag(host) == PREVIOUS


def test_undo_refuses_while_a_deploy_holds_the_lock(host: Path):
    _migrated_host(host)
    hold_lock(host, os.getpid())

    completed = _undo(host)

    assert completed.returncode == 1
    assert f"process {os.getpid()} holds" in completed.stdout + completed.stderr
    assert calls(host) == []
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]
