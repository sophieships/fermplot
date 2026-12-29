"""Tests for scripts/ops/alpha-deploy.sh against a stub box and a checkout with two releases."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    OLD_COPY,
    STACK,
    UPGRADE,
    Releases,
    add_copy,
    add_image,
    assert_seeds_unchanged,
    build_releases,
    calls,
    commit_release,
    current,
    databases,
    hold_lock,
    image_tag,
    private_releases,
    registry_digest,
    run_script,
    running,
)
from tests.ops_host_fixtures import releases as releases

pytestmark = pytest.mark.tooling


def _build_migrated_release(root: Path) -> Releases:
    releases = build_releases(root)
    state = releases.host / "state"
    (state / f"head-{releases.new}").write_text("rev_02")
    completed = releases.deploy("--allow-migration", releases.new)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    (state / "running-image").write_text(f"ghcr.io/sophieships/fermplot/backend:{releases.new}\n")
    (state / "calls").write_text("")
    (state / "compose-calls").write_text("")
    return releases


@pytest.fixture
def migrated_release(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Releases]:
    yield private_releases("migrated", _build_migrated_release, tmp_path, tmp_path_factory)
    assert_seeds_unchanged()


@pytest.mark.parametrize(
    ("go", "target", "reason"),
    [(False, "live", "needs Sophie's go"), (True, "new", "the copy records")],
    ids=["no-go", "wrong-tag"],
)
def test_alpha_undo_refuses_without_go_or_the_copys_tag(
    migrated_release: Releases, go: bool, target: str, reason: str
):
    releases = migrated_release
    flags = ("--allow-migration",) if go else ()

    completed = releases.deploy("--undo", *flags, getattr(releases, target))

    assert completed.returncode == 1
    assert reason in completed.stderr
    assert calls(releases.host) == []
    assert image_tag(releases.host) == releases.new
    assert releases.box_compose() == "new"
    assert databases(releases.host) == ["fermplot", "fermplot_premigration_<time>"]


def test_alpha_undo_starts_with_previous_compose_installs_its_files_and_smokes(
    migrated_release: Releases,
):
    releases = migrated_release

    completed = releases.deploy("--undo", "--allow-migration", releases.live)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert image_tag(releases.host) == releases.live
    assert current(releases.host) == "rev_01"
    assert databases(releases.host) == ["fermplot", "fermplot_failed_<time>"]
    state = releases.host / "state"
    compose_calls = (state / "compose-calls").read_text().splitlines()
    up = [call.split("|") for call in compose_calls if "|up -d --wait --remove-orphans|" in call]
    assert len(up) == 1 and up[0][3:5] == ["name: new", "name: live"]
    assert up[0][1].startswith(".alpha-deploy/run.")
    assert calls(releases.host)[-1] == "smoke"
    assert (state / "compose-at-smoke").read_text().startswith("name: live\n")
    assert (releases.host / "deploy/docker/nginx/nginx.conf.template").read_text() == "live\n"
    assert releases.box_compose() == "live"


def test_alpha_undo_keeps_the_staged_files_when_starting_the_restored_stack_fails(
    migrated_release: Releases,
):
    releases = migrated_release
    state = releases.host / "state"
    (state / "crash-up").touch()

    completed = releases.deploy("--undo", "--allow-migration", releases.live)

    assert completed.returncode == 1
    output = completed.stdout + completed.stderr
    assert f"set IMAGE_TAG={releases.live}" in output
    assert "Do not run the undo again." in output
    compose_calls = (state / "compose-calls").read_text().splitlines()
    prod_file = next(
        call.split("|")[1] for call in compose_calls if "|up -d --wait --remove-orphans|" in call
    )
    assert (releases.host / "deploy" / prod_file).read_text().startswith("name: live\n")
    assert "smoke" not in calls(releases.host)
    assert databases(releases.host) == ["fermplot", "fermplot_failed_<time>"]


def test_alpha_undo_prints_a_recovery_command_that_runs_on_the_rehearsal_box(
    migrated_release: Releases,
):
    releases = migrated_release
    host = releases.host
    (host / "state" / "crash-up").touch()

    completed = releases.deploy("--undo", "--allow-migration", releases.live)

    assert completed.returncode == 1
    log = next((host / "home").glob("alpha-deploy-*-undo.log"))
    command = log.read_text().splitlines()[-1].strip()
    assert " --apply-release " in command
    recovery = host / "recover.sh"
    recovery.write_text(command + "\n")

    recovered = run_script(host, recovery, FERMPLOT_DEPLOY_DIR=str(host))

    assert recovered.returncode == 0, recovered.stdout + recovered.stderr
    assert image_tag(host) == releases.live
    assert current(host) == "rev_01"
    assert running(host) == STACK
    assert releases.box_compose() == "live"
    assert UPGRADE not in calls(host)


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
    host = releases.host
    (host / "state" / "smoke").write_text("fail\npass\n")
    repo = "ghcr.io/sophieships/fermplot/backend"
    live = f"{repo}:{releases.live}"
    digest = registry_digest(releases.live)
    add_image(host, live, "2026-12-06 00:00:00", digest=digest.split("@")[1])
    for day, tag in ((5, "sha-stale"), (7, "sha-newer"), (8, releases.new)):
        add_image(host, f"{repo}:{tag}", f"2026-12-0{day} 00:00:00")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert f"{releases.live} is live again" in completed.stderr
    assert image_tag(host) == releases.live
    assert releases.box_compose() == "live"
    recorded = calls(host)
    assert recorded.count("smoke") == 2
    smoke = recorded.index("smoke")
    forward, back = recorded[:smoke], recorded[smoke:]
    assert [call for call in forward if call.startswith("remove ")] == [f"remove {repo}:sha-stale"]
    assert back.index(f"tag {digest} {live}") < back.index("up -d --wait --remove-orphans")
    assert not any(call.startswith("pull") for call in back)
    assert running(host) == STACK
    assert releases.log() == [releases.entry("code-only", "fail", "yes")]


def test_a_migration_that_leaves_the_pilot_plan_stale_stays_deployed_and_names_the_reactivation(
    releases: Releases,
):
    (releases.host / "state" / f"head-{releases.new}").write_text("rev_02")
    (releases.host / "state" / "smoke").write_text("stale-plan\n")

    completed = releases.deploy("--allow-migration", releases.new)

    assert completed.returncode == 1
    assert f"Deployed {releases.new}, but the active pilot plan" in completed.stderr
    assert "docs/ops/scientific-readiness.md#pilot-plan-reactivation" in completed.stderr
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
    assert "docs/ops/scientific-readiness.md#pilot-plan-reactivation" in completed.stderr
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
    assert "./scripts/ops/undo-migration.sh'" in completed.stderr
    assert (
        f"scripts/ops/alpha-deploy.sh --undo --allow-migration {releases.live}" in completed.stderr
    )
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
        f"ghcr.io/sophieships/fermplot/backend:{releases.live}\n"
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
    old = commit_release(releases.repo, "old")
    script.write_text(this_checkout)

    completed = releases.deploy(old)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert not [call for call in calls(releases.host) if call.startswith("old-deploy")]
    assert "up -d --wait --remove-orphans" in calls(releases.host)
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
    assert image_tag(releases.host) == releases.live
    assert releases.box_compose() == "live"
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
    env_file = releases.host / "deploy" / ".env.prod"
    env_file.write_text(env_file.read_text().replace(releases.live, releases.new))
    (releases.host / "state" / "running-image").write_text(
        f"ghcr.io/sophieships/fermplot/backend:{releases.new}\n"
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
        f"ghcr.io/sophieships/fermplot/backend:{releases.new}\n"
    )
    (releases.host / "state" / "current").write_text("rev_02")
    (releases.host / "state" / "head").write_text("rev_02")
    (releases.host / "state" / f"head-{releases.live}").write_text("rev_01")
    (releases.host / "state" / "smoke").write_text("fail\n")

    completed = releases.deploy("--allow-migration", releases.new)

    assert completed.returncode == 1
    assert "./scripts/ops/undo-migration.sh'" in completed.stderr
    assert (
        f"scripts/ops/alpha-deploy.sh --undo --allow-migration {releases.live}" in completed.stderr
    )
    assert image_tag(releases.host) == releases.new
    assert releases.log()[-1] == (releases.entry("migration", "fail", "no"))


def test_a_third_tag_is_refused_while_the_container_and_the_env_file_name_two_tags(
    releases: Releases,
):
    third = commit_release(releases.repo, "third")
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


def test_a_lock_taken_after_classification_prevents_live_file_replacement(releases: Releases):
    state = releases.host / "state"
    lock = hold_lock(releases.host, os.getpid())
    lock.rename(state / "lock-before-detached")
    before = (releases.host / "deploy" / "docker-compose.prod.yml").read_text()

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert (state / "compose-before-detached").read_text() == before
    assert releases.box_compose() == "live"
    assert image_tag(releases.host) == releases.live
    assert not any(call.startswith(("stop", "up")) for call in calls(releases.host))
    assert "Could not take the deploy lock" in completed.stderr


def test_a_code_only_alpha_deploy_refuses_to_migrate_after_the_stamp_changes(releases: Releases):
    state = releases.host / "state"
    (state / f"head-{releases.new}").write_text("rev_02")
    (state / "current").write_text("rev_02")
    (state / "revision-before-detached").write_text("rev_01")

    completed = releases.deploy(releases.new)

    assert completed.returncode == 1
    assert (
        f"alpha-deploy.sh --allow-migration {releases.new}" in completed.stdout + completed.stderr
    )
    assert not any(call.startswith("stop") for call in calls(releases.host))
    assert UPGRADE not in calls(releases.host)
    assert current(releases.host) == "rev_01"
    assert image_tag(releases.host) == releases.live
