"""Tests for scripts/ops/alpha-deploy.sh against a stub box and a checkout with two releases."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.ops_host_fixtures import (
    calls,
    current,
    databases,
    image_tag,
    OPS,
    run_script,
    running,
    set_revisions,
    STACK,
    stub_host,
)


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box whose state starts with the whole stack running."""
    return stub_host(tmp_path)


@dataclass(frozen=True)
class Releases:
    """A checkout on the Mac with two published commits, and the box they deploy to."""

    host: Path
    repo: Path
    live: str
    new: str

    def deploy(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run alpha-deploy.sh from the checkout against the stub box."""
        return run_script(
            self.host,
            self.repo / "scripts" / "ops" / "alpha-deploy.sh",
            *args,
            FERMPLOT_ALPHA_DEPLOY_DIR=str(self.host / "deploy"),
            FERMPLOT_ALPHA_DEPLOY_LOG=str(self.host / "log" / "alpha-deploys.log"),
            FERMPLOT_ALPHA_URL="http://alpha.test",
        )

    def log(self) -> list[str]:
        """Return the deploy log's lines without their timestamps."""
        log = self.host / "log" / "alpha-deploys.log"
        if not log.exists():
            return []
        return [line.split(" ", 1)[1] for line in log.read_text().splitlines()]

    def box_compose(self) -> str:
        """Return the release named by the compose file on the box."""
        return (self.host / "deploy" / "docker-compose.prod.yml").read_text().strip()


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


def _commit(repo: Path, release: str) -> str:
    (repo / "docker-compose.prod.yml").write_text(f"{release}\n")
    (repo / "docker" / "nginx" / "nginx.conf.template").write_text(f"{release}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-gpg-sign", "-m", release)
    return "sha-" + _git(repo, "rev-parse", "--short=9", "HEAD")


@pytest.fixture
def releases(host: Path) -> Releases:
    """Two commits of the deploy files, the first one live on the box."""
    repo = host / "mac"
    (repo / "scripts" / "ops").mkdir(parents=True)
    (repo / "docker" / "nginx").mkdir(parents=True)
    (repo / "backend").mkdir()
    (repo / "backend" / "pyproject.toml").write_text("")
    (repo / "docker-compose.base.yml").write_text("")
    for name in ("alpha-deploy.sh", "deploy.sh", "detached.sh", "undo-migration.sh"):
        shutil.copy(OPS / name, repo / "scripts" / "ops" / name)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    live = _commit(repo, "live")
    shutil.copytree(repo / "scripts", host / "deploy" / "scripts")
    shutil.copytree(repo / "docker", host / "deploy" / "docker")
    shutil.copy(repo / "docker-compose.prod.yml", host / "deploy")
    new = _commit(repo, "new")
    set_revisions(host, head="rev_01", current="rev_01")
    (host / "state" / "running-image").write_text(f"ghcr.io/sophieships/fermplot-backend:{live}\n")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write(f"IMAGE_TAG={live}\n")
    return Releases(host=host, repo=repo, live=live, new=new)


def test_a_code_only_release_deploys_the_files_of_its_commit_and_logs_the_deploy(
    releases: Releases,
):
    completed = releases.deploy(releases.new)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert image_tag(releases.host) == releases.new
    assert releases.box_compose() == "new"
    assert "restart nginx" in calls(releases.host)
    assert calls(releases.host)[-1] == "smoke"
    assert releases.log() == [
        f"from={releases.live} to={releases.new} kind=code-only smoke=pass rolled_back=no"
    ]


def test_a_failed_smoke_check_puts_the_previous_tag_and_its_files_back(releases: Releases):
    (releases.host / "state" / "smoke").write_text("fail\npass\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"{releases.live} is live again" in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
    assert calls(releases.host).count("smoke") == 2
    assert running(releases.host) == STACK
    assert releases.log() == [
        f"from={releases.live} to={releases.new} kind=code-only smoke=fail rolled_back=yes"
    ]


def test_a_failed_smoke_check_on_the_previous_tag_too_is_reported(releases: Releases):
    (releases.host / "state" / "smoke").write_text("fail\nfail\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert "Alpha needs attention" in completed.stderr
    assert releases.log() == [
        f"from={releases.live} to={releases.new} kind=code-only smoke=fail rolled_back=failed"
    ]


@pytest.mark.parametrize(
    ("head", "generation", "reason"),
    [("rev_02", None, "needs Sophie's go"), ("rev_01", "2", "slot rebuild")],
    ids=["migration", "rebuild"],
)
def test_a_release_that_is_not_code_only_is_refused_before_anything_stops(
    releases: Releases, head: str, generation: str | None, reason: str
):
    (releases.host / "state" / f"head-{releases.new}").write_text(head)
    if generation is not None:
        (releases.host / "state" / "generation").write_text(f"{generation}\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert reason in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
    assert not {call.split()[0] for call in calls(releases.host)} - {"pull", "run"}
    assert running(releases.host) == STACK
    assert releases.log() == []


def test_an_allowed_migration_that_fails_its_smoke_check_keeps_its_code_and_names_the_undo(
    releases: Releases,
):
    (releases.host / "state" / f"head-{releases.new}").write_text("rev_02")
    (releases.host / "state" / "smoke").write_text("fail\n")

    completed = releases.deploy("--allow-migration", releases.new)

    assert completed.returncode == 1
    assert "./scripts/ops/undo-migration.sh --yes" in completed.stderr
    assert f"scripts/ops/alpha-deploy.sh {releases.live}" in completed.stderr
    assert image_tag(releases.host) == releases.new
    assert current(releases.host) == "rev_02"
    assert databases(releases.host) == ["fermplot", "fermplot_premigration_<time>"]
    assert calls(releases.host).count("smoke") == 1
    assert releases.log() == [
        f"from={releases.live} to={releases.new} kind=migration smoke=fail rolled_back=no"
    ]


def test_a_migration_refused_before_it_starts_goes_back_to_the_previous_tag(releases: Releases):
    (releases.host / "state" / f"head-{releases.new}").write_text("rev_02")
    (releases.host / "state" / "free-kb").write_text("1\n")

    completed = releases.deploy("--allow-migration", releases.new)

    assert completed.returncode == 1
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
    assert current(releases.host) == "rev_01"
    assert running(releases.host) == STACK
    assert releases.log() == [
        f"from={releases.live} to={releases.new} kind=migration smoke=not-run rolled_back=yes"
    ]


def test_a_tag_that_names_no_commit_is_refused_before_the_box_is_asked(releases: Releases):
    completed = releases.deploy("sha-0000000")

    assert completed.returncode == 1
    assert "does not name a commit" in completed.stderr
    assert calls(releases.host) == []


def test_a_release_from_before_classify_is_classified_by_this_checkout(releases: Releases):
    script = releases.repo / "scripts" / "ops" / "deploy.sh"
    this_checkout = script.read_text()
    script.write_text('#!/usr/bin/env bash\necho "old-deploy $#" >> "$STUB_STATE/calls"\n')
    old = _commit(releases.repo, "old")
    script.write_text(this_checkout)

    completed = releases.deploy(old)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert [call for call in calls(releases.host) if call.startswith("old-deploy")] == [
        "old-deploy 0"
    ]
    assert releases.log() == [
        f"from={releases.live} to={old} kind=code-only smoke=pass rolled_back=no"
    ]
