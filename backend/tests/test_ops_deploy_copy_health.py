"""Tests for scripts/ops/deploy.sh waiting for a healthy db after the copy it takes."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    OLD_COPY,
    STACK,
    UPGRADE,
    add_copy,
    calls,
    current,
    deploy,
    running,
    set_db_health,
    set_revisions,
    stub_host,
)

pytestmark = pytest.mark.tooling


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box whose state starts with the whole stack running."""
    return stub_host(tmp_path)


def between_the_copy_and_the_migration(host: Path) -> list[str]:
    recorded = calls(host)
    [copy] = [index for index, call in enumerate(recorded) if call.startswith("copy ")]
    return recorded[copy + 1 : recorded.index(UPGRADE)]


def copy_note(host: Path) -> str:
    [note] = [path.read_text().strip() for path in (host / "state").glob("note-*")]
    return note


def test_a_copy_that_leaves_the_db_unhealthy_waits_for_it_then_migrates_once(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    set_db_health(host, "unhealthy", "unhealthy", "healthy")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert between_the_copy_and_the_migration(host) == [
        "health fermplot-db",
        "sleep",
        "health fermplot-db",
        "sleep",
        "health fermplot-db",
    ]
    assert calls(host).count(UPGRADE) == 1
    assert calls(host)[-1] == "up -d --wait --remove-orphans"
    assert current(host) == "rev_02"
    assert running(host) == STACK
    assert copy_note(host) == "image_tag=sha-old from=rev_01 to=rev_02 state=migrated"


def test_the_wait_reads_the_db_container_of_the_env_file(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("CONTAINER_PREFIX=fermplot-next\n")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert between_the_copy_and_the_migration(host) == ["health fermplot-next-db"]


def test_a_db_that_stays_unhealthy_after_the_copy_is_refused_with_writers_stopped(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    set_db_health(host, "unhealthy")

    completed = deploy(host)

    assert completed.returncode == 1
    assert "Refusing to migrate: fermplot-db still reports 'unhealthy'" in completed.stderr
    assert "writers stay stopped and nothing was migrated" in completed.stderr
    assert "deploy sha-old, which needs no migration" in completed.stderr
    assert calls(host).count("health fermplot-db") > 1
    assert calls(host)[-1] == "health fermplot-db"
    assert UPGRADE not in calls(host)
    assert "up -d --wait --remove-orphans" not in calls(host)
    assert running(host) == ["db", "frontend", "nginx"]
    assert current(host) == "rev_01"
    assert copy_note(host) == "image_tag=sha-old from=rev_01 to=rev_02 state=pending"


@pytest.mark.parametrize(
    ("head", "revision", "kept_copy"),
    [
        ("rev_01", "", None),
        ("rev_01", "rev_01", None),
        ("rev_03", "rev_02", "image_tag=sha-older from=rev_01 to=rev_03 state=pending"),
    ],
    ids=["empty-database", "code-only", "kept-copy"],
)
def test_a_deploy_that_takes_no_copy_does_not_wait_for_the_db(
    host: Path, head: str, revision: str, kept_copy: str | None
):
    set_revisions(host, head=head, current=revision)
    if kept_copy is not None:
        add_copy(host, OLD_COPY, kept_copy)
    set_db_health(host, "unhealthy")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert not [call for call in calls(host) if call.startswith(("health ", "sleep", "copy "))]
    assert current(host) == head
    assert running(host) == STACK
