"""Tests for the CloudWatch log setting of scripts/ops/deploy.sh and alpha-slot.sh."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.ops_host_fixtures import deploy, set_revisions, slot, stub_host, stub_slot

pytestmark = pytest.mark.tooling


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box whose state starts with the whole stack running."""
    return stub_host(tmp_path)


@pytest.fixture
def slot_host(tmp_path: Path) -> Path:
    """A box at one revision whose slot is ready for a swap."""
    host = stub_slot(stub_host(tmp_path))
    set_revisions(host, head="rev_01", current="rev_01")
    return host


def compose_extras(host: Path, command: str) -> list[str]:
    """Return the compose files after base and prod that each ``command`` call received."""
    recorded = (host / "state" / "compose-calls").read_text().splitlines()
    return [
        fields[5]
        for fields in (line.split("|") for line in recorded)
        if fields[2].strip() == command
    ]


@pytest.mark.parametrize(
    ("log_group", "compose_file", "extras"),
    [
        (True, True, "./docker-compose.cloudwatch.yml"),
        (True, False, ""),
        (False, True, ""),
    ],
)
def test_a_log_group_sends_the_logs_to_cloudwatch_when_the_release_has_its_compose_file(
    host: Path, log_group: bool, compose_file: bool, extras: str
):
    set_revisions(host, head="rev_01", current="rev_01")
    env_file = host / "deploy" / ".env.prod"
    if log_group:
        env_file.write_text(env_file.read_text() + "FERMPLOT_LOG_GROUP=fermplot-alpha\n")
    if compose_file:
        (host / "deploy" / "docker-compose.cloudwatch.yml").write_text("")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert compose_extras(host, "up -d --wait --remove-orphans") == [extras]


def test_a_swap_names_the_cloudwatch_file_for_each_env_file_that_sets_a_log_group(
    slot_host: Path,
):
    env_prod = slot_host / "deploy" / ".env.prod"
    env_prod.write_text(env_prod.read_text() + "FERMPLOT_LOG_GROUP=fermplot-alpha\n")
    (slot_host / "deploy" / "docker-compose.cloudwatch.yml").write_text("")

    completed = slot(slot_host, "swap")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert compose_extras(slot_host, "down") == [""]
    assert compose_extras(slot_host, "stop") == ["docker-compose.cloudwatch.yml"]
    assert compose_extras(slot_host, "up -d --wait --remove-orphans") == [
        "./docker-compose.cloudwatch.yml"
    ]
