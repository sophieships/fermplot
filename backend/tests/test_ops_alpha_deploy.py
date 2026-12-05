"""Tests for scripts/ops/alpha-deploy.sh against a stub box and a checkout with two releases."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    OLD_COPY,
    OPS,
    STACK,
    add_copy,
    calls,
    current,
    databases,
    hold_lock,
    image_tag,
    registry_digest,
    run_script,
    running,
    set_revisions,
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

    def deploy(self, *args: str, **environment: str) -> subprocess.CompletedProcess[str]:
        """Run alpha-deploy.sh from the checkout against the stub box."""
        return run_script(
            self.host,
            self.repo / "scripts" / "ops" / "alpha-deploy.sh",
            *args,
            FERMPLOT_ALPHA_DEPLOY_DIR=str(self.host / "deploy"),
            FERMPLOT_ALPHA_DEPLOY_LOG=str(self.host / "log" / "alpha-deploys.log"),
            FERMPLOT_ALPHA_URL="http://alpha.test",
            **environment,
        )

    def log(self) -> list[str]:
        """Return the deploy log's lines without their timestamps."""
        log = self.host / "log" / "alpha-deploys.log"
        if not log.exists():
            return []
        return [line.split(" ", 1)[1] for line in log.read_text().splitlines()]

    def entry(
        self, kind: str, smoke: str, rolled_back: str, *, to: str = "", to_images: str = ""
    ) -> str:
        """The log line of a deploy from the live tag to ``to``, the new tag by default."""
        to = to or self.new
        return (
            f"from={self.live} from_images={registry_digest(self.live)} "
            f"to={to} to_images={to_images or registry_digest(to)} "
            f"kind={kind} smoke={smoke} rolled_back={rolled_back}"
        )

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
    for name in (
        "alpha-deploy.sh",
        "deploy.sh",
        "deploy-lock.sh",
        "detached.sh",
        "undo-migration.sh",
    ):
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
    assert releases.log() == [releases.entry("code-only", "pass", "no")]


def test_a_failed_smoke_check_puts_the_previous_tag_and_its_files_back(releases: Releases):
    (releases.host / "state" / "smoke").write_text("fail\npass\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"{releases.live} is live again" in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
    assert calls(releases.host).count("smoke") == 2
    back = calls(releases.host)[calls(releases.host).index("smoke") :]
    pin = (
        f"tag {registry_digest(releases.live)} ghcr.io/sophieships/fermplot-backend:{releases.live}"
    )
    assert back.index(pin) < back.index("up -d --remove-orphans")
    assert not any(call.startswith("pull") for call in back)
    assert running(releases.host) == STACK
    assert releases.log() == [releases.entry("code-only", "fail", "yes")]


def test_a_migration_that_leaves_the_pilot_plan_stale_stays_deployed_and_names_the_reactivation(
    releases: Releases,
):
    (releases.host / "state" / f"head-{releases.new}").write_text("rev_02")
    (releases.host / "state" / "smoke").write_text("stale-plan\n")

    completed = releases.deploy("--allow-migration", releases.new)

    assert completed.returncode == 1
    assert f"Deployed {releases.new}, but the active pilot plan" in completed.stderr
    assert '"Pilot plan and rate results"' in completed.stderr
    assert "undo-migration.sh" not in completed.stderr
    assert image_tag(releases.host) == releases.new
    assert current(releases.host) == "rev_02"
    assert calls(releases.host).count("smoke") == 1
    assert releases.log() == [releases.entry("migration", "stale-plan", "no")]


def test_a_failed_smoke_check_that_goes_back_onto_a_stale_plan_names_the_reactivation(
    releases: Releases,
):
    (releases.host / "state" / "smoke").write_text("fail\nstale-plan\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"{releases.live} is live again and passes the smoke check, but" in completed.stderr
    assert '"Pilot plan and rate results"' in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert releases.log() == [releases.entry("code-only", "fail", "yes")]


def test_a_failed_smoke_check_on_the_previous_tag_too_is_reported(releases: Releases):
    (releases.host / "state" / "smoke").write_text("fail\nfail\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert "Alpha needs attention" in completed.stderr
    assert releases.log() == [releases.entry("code-only", "fail", "failed")]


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
    assert releases.log() == [releases.entry("migration", "fail", "no")]


def test_a_migration_refused_before_it_starts_goes_back_to_the_previous_tag(releases: Releases):
    (releases.host / "state" / f"head-{releases.new}").write_text("rev_02")
    (releases.host / "state" / "free-kb").write_text("1\n")

    completed = releases.deploy("--allow-migration", releases.new)

    assert completed.returncode == 1
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
    assert current(releases.host) == "rev_01"
    assert running(releases.host) == STACK
    assert releases.log() == [releases.entry("migration", "not-run", "yes")]


def test_a_live_image_without_a_registry_digest_is_refused_before_anything_changes(
    releases: Releases,
):
    (releases.host / "state" / "pruned").write_text(
        f"ghcr.io/sophieships/fermplot-backend:{releases.live}\n"
    )

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"no registry digest for the images of {releases.live}" in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
    assert running(releases.host) == STACK
    assert releases.log() == []


def test_a_tag_that_names_no_commit_is_refused_before_the_box_is_asked(releases: Releases):
    completed = releases.deploy("sha-0000000")

    assert completed.returncode == 1
    assert "does not name a commit" in completed.stderr
    assert calls(releases.host) == []


def test_the_box_runs_the_deploy_script_of_this_checkout_and_not_the_one_of_the_tag(
    releases: Releases,
):
    script = releases.repo / "scripts" / "ops" / "deploy.sh"
    this_checkout = script.read_text()
    script.write_text('#!/usr/bin/env bash\necho "old-deploy $#" >> "$STUB_STATE/calls"\n')
    old = _commit(releases.repo, "old")
    script.write_text(this_checkout)

    completed = releases.deploy(old)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert not [call for call in calls(releases.host) if call.startswith("old-deploy")]
    assert "up -d --remove-orphans" in calls(releases.host)
    assert releases.log() == [releases.entry("code-only", "pass", "no", to=old)]


def test_a_failed_code_only_deploy_never_names_the_undo_of_an_old_migration(releases: Releases):
    state = releases.host / "state"
    add_copy(releases.host, OLD_COPY, "image_tag=sha-older from=rev_00 to=rev_01 state=migrated")
    (state / f"head-{releases.live}").write_text("rev_00")
    (state / "smoke").write_text("fail\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert "undo-migration.sh" not in completed.stderr
    assert "it answered 'behind'" in completed.stderr
    assert f"scripts/ops/alpha-deploy.sh {releases.live}" in completed.stderr
    assert databases(releases.host) == ["fermplot", "fermplot_premigration_<time>"]
    assert releases.log() == [releases.entry("code-only", "fail", "no")]


def test_a_deploy_that_outlasts_the_wait_is_left_running_and_nothing_goes_back(
    releases: Releases,
):
    (releases.host / "state" / "ssh-drops").write_text("during-the-deploy")

    completed = releases.deploy(releases.new, FERMPLOT_ALPHA_DEPLOY_WAIT="0")

    assert completed.returncode == 1
    assert "is still running on the box, so nothing was put back" in completed.stderr
    assert "tail -f ~/alpha-deploy-" in completed.stderr
    assert image_tag(releases.host) == releases.new
    assert releases.box_compose() == "new"
    assert "smoke" not in calls(releases.host)
    assert releases.log() == [releases.entry("code-only", "still-running", "no", to_images="none")]


def test_a_dropped_session_waits_for_the_deploy_and_then_runs_the_smoke_check(
    releases: Releases,
):
    (releases.host / "state" / "ssh-drops").write_text("after-the-deploy")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert calls(releases.host)[-1] == "smoke"
    assert releases.log() == [releases.entry("code-only", "pass", "no")]


def test_a_rerun_after_a_deploy_left_running_goes_back_to_the_tag_from_before_it(
    releases: Releases,
):
    # Both deploys start in the same second.
    clock = releases.host / "bin" / "date"
    clock.write_text("#!/usr/bin/env bash\necho 20261117T010800Z\n")
    clock.chmod(0o755)
    (releases.host / "state" / "ssh-drops").write_text("during-the-deploy")
    assert releases.deploy(releases.new, FERMPLOT_ALPHA_DEPLOY_WAIT="0").returncode == 1
    (releases.host / "state" / "ssh-drops").unlink()
    (releases.host / "state" / "running-image").write_text(
        f"ghcr.io/sophieships/fermplot-backend:{releases.new}\n"
    )
    (releases.host / "state" / "smoke").write_text("fail\npass\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"{releases.live} is live again" in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
    assert releases.log()[-1] == (releases.entry("code-only", "fail", "yes"))


def test_a_rerun_after_a_migration_left_running_names_the_undo(releases: Releases):
    log = releases.host / "log" / "alpha-deploys.log"
    log.parent.mkdir()
    log.write_text(
        f"2026-11-16T12:00:00Z {releases.entry('migration', 'still-running', 'no', to_images='none')}\n"
    )
    env_file = releases.host / "deploy" / ".env.prod"
    env_file.write_text(env_file.read_text().replace(releases.live, releases.new))
    (releases.host / "state" / "running-image").write_text(
        f"ghcr.io/sophieships/fermplot-backend:{releases.new}\n"
    )
    (releases.host / "state" / "current").write_text("rev_02")
    (releases.host / "state" / "head").write_text("rev_02")
    (releases.host / "state" / f"head-{releases.live}").write_text("rev_01")
    (releases.host / "state" / "smoke").write_text("fail\n")

    completed = releases.deploy("--allow-migration", releases.new)

    assert completed.returncode == 1
    assert "undo-migration.sh --yes" in completed.stderr
    assert f"scripts/ops/alpha-deploy.sh {releases.live}" in completed.stderr
    assert image_tag(releases.host) == releases.new
    assert releases.log()[-1] == (releases.entry("migration", "fail", "no"))


def test_a_third_tag_is_refused_while_the_container_and_the_env_file_name_two_tags(
    releases: Releases,
):
    third = _commit(releases.repo, "third")
    env_file = releases.host / "deploy" / ".env.prod"
    env_file.write_text(env_file.read_text().replace(releases.live, releases.new))

    completed = releases.deploy(third)

    assert completed.returncode == 1
    assert f"runs {releases.live} and .env.prod names {releases.new}" in completed.stderr
    assert f"alpha-deploy.sh {releases.new} finishes that deploy" in completed.stderr
    assert calls(releases.host) == []
    assert image_tag(releases.host) == releases.new
    assert releases.box_compose() == "live"
    assert releases.log() == []


def test_the_tag_to_go_back_to_is_the_one_the_backend_container_runs(releases: Releases):
    env_file = releases.host / "deploy" / ".env.prod"
    env_file.write_text(env_file.read_text().replace(releases.live, releases.new))
    (releases.host / "state" / "smoke").write_text("fail\npass\n")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"{releases.live} is live again" in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert releases.log() == [releases.entry("code-only", "fail", "yes")]


def test_a_tag_from_before_the_newest_migration_is_refused(releases: Releases):
    (releases.host / "state" / "current").write_text("rev_02")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert "does not know the revision the database is at" in completed.stderr
    assert image_tag(releases.host) == releases.live
    assert running(releases.host) == STACK
    assert releases.log() == []


def test_a_deploy_is_refused_while_a_deploy_or_an_undo_runs_on_the_box(releases: Releases):
    hold_lock(releases.host, os.getpid())

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"process {os.getpid()} on " in completed.stderr
    assert "rm -r " in completed.stderr
    assert calls(releases.host) == []
    assert image_tag(releases.host) == releases.live
