"""Tests for scripts/ops/deploy.sh against a stub box."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.ops_host_fixtures import (
    GENERATION,
    OLD_COPY,
    STACK,
    UPGRADE,
    add_copy,
    add_image,
    calls,
    current,
    databases,
    deploy,
    registry_digest,
    running,
    set_revisions,
    stub_host,
)

pytestmark = pytest.mark.tooling

BACKEND = "ghcr.io/sophieships/fermplot/backend"
FRONTEND = "ghcr.io/sophieships/fermplot/frontend"


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A stub box whose state starts with the whole stack running."""
    return stub_host(tmp_path)


def test_matching_head_deploys_with_a_single_up(host: Path):
    set_revisions(host, head="rev_01", current="rev_01")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert calls(host) == [
        "pull",
        GENERATION,
        "run alembic heads",
        "run alembic current",
        "up -d --wait --remove-orphans",
    ]


def test_docker_volume_shortage_refuses_before_a_pull_and_allows_cached_deploy(host: Path):
    set_revisions(host, head="rev_01", current="rev_01")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-target\n")
    add_image(host, f"{BACKEND}:sha-old", "2026-12-01 00:00:00", size_mb=300)
    add_image(host, f"{FRONTEND}:sha-old", "2026-12-01 00:00:00", size_mb=250)
    add_image(host, f"{BACKEND}:sha-target", "2026-12-08 00:00:00", size_mb=100)
    (host / "state" / "docker-free-kb").write_text("512000\n")

    refused = deploy(host)

    assert refused.returncode == 1
    assert "500 MB free in /var/lib/docker" in refused.stderr
    assert "550 MB needed for the image pull; nothing was stopped" in refused.stderr
    assert calls(host) == []
    assert running(host) == STACK

    completed = deploy(host, FERMPLOT_SKIP_PULL="1")

    assert completed.returncode == 0, completed.stderr
    assert calls(host) == [
        GENERATION,
        "run alembic heads",
        "run alembic current",
        "up -d --wait --remove-orphans",
    ]


def test_stale_image_removal_waits_for_health_and_reports_failures(host: Path):
    set_revisions(host, head="rev_01", current="rev_01")
    add_image(host, f"{BACKEND}:sha-newest", "2026-12-08 00:00:00")
    add_image(host, f"{BACKEND}:sha-second", "2026-12-07 00:00:00")
    add_image(host, f"{BACKEND}:sha-stale", "2026-12-06 00:00:00")
    add_image(host, f"{FRONTEND}:sha-stale", "2026-12-06 00:00:00")
    (host / "state" / "remove-fails").write_text(f"{BACKEND}:sha-stale\n")
    (host / "state" / "crash-up").touch()

    failed = deploy(host)

    assert failed.returncode == 1
    assert calls(host)[-1] == "up -d --wait --remove-orphans"
    assert not any(call.startswith("remove ") for call in calls(host))

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert f"could not remove stale image {BACKEND}:sha-stale" in completed.stderr
    assert calls(host)[-3:] == [
        "up -d --wait --remove-orphans",
        f"remove {BACKEND}:sha-stale",
        f"remove {FRONTEND}:sha-stale",
    ]


def test_pending_revision_drains_writers_then_copies_and_migrates_once_before_restart(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert calls(host) == [
        "pull",
        GENERATION,
        "run alembic heads",
        "run alembic current",
        "stop backend worker",
        "up --no-start --no-recreate --remove-orphans",
        "ps --status running --services backend worker",
        "copy fermplot_premigration_<time>",
        "health fermplot-db",
        UPGRADE,
        "run alembic current",
        "up -d --wait --remove-orphans",
    ]
    assert "alembic current: rev_02" in completed.stdout
    assert current(host) == "rev_02"
    assert running(host) == STACK


def test_code_only_approval_refuses_a_pending_migration_before_anything_stops(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "db-needs-recreate").touch()
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-new\n")

    completed = deploy(host, FERMPLOT_APPROVED_DEPLOY_KIND="code-only")

    assert calls(host) == ["pull", GENERATION, "run alembic heads", "run alembic current"]
    assert completed.returncode == 1
    assert "alpha-deploy.sh --allow-migration sha-new" in completed.stderr
    assert "Nothing was stopped" in completed.stderr
    assert current(host) == "rev_01"
    assert running(host) == STACK


def test_the_copy_is_taken_with_the_writers_stopped_and_records_the_way_back(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert (host / "state" / "running-at-copy").read_text().split() == ["db", "frontend", "nginx"]
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]
    [note] = [path.read_text().strip() for path in (host / "state").glob("note-*")]
    assert note == "image_tag=sha-old from=rev_01 to=rev_02 state=migrated"


def test_an_older_copy_is_dropped_once_the_new_copy_exists(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    add_copy(host, OLD_COPY, "image_tag=sha-older from=rev_00 to=rev_01 state=migrated")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]
    assert f"Dropped the older copy {OLD_COPY}" in completed.stdout


def test_a_failed_copy_keeps_the_older_copy_and_does_not_migrate(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    add_copy(host, OLD_COPY, "image_tag=sha-older from=rev_00 to=rev_01 state=migrated")
    (host / "state" / "crash-copy").touch()

    completed = deploy(host)

    assert completed.returncode != 0
    assert OLD_COPY in (host / "state" / "databases").read_text()
    assert UPGRADE not in calls(host)
    assert current(host) == "rev_01"


def test_a_rerun_of_a_half_finished_migration_keeps_the_copy_from_before_it(host: Path):
    set_revisions(host, head="rev_03", current="rev_02")
    add_copy(host, OLD_COPY, "image_tag=sha-older from=rev_01 to=rev_03 state=pending")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert f"Keeping {OLD_COPY}" in completed.stdout
    assert not [call for call in calls(host) if call.startswith("copy ")]
    assert (host / "state" / f"note-{OLD_COPY}").read_text().strip() == (
        "image_tag=sha-older from=rev_01 to=rev_03 state=migrated"
    )
    assert current(host) == "rev_03"


def test_a_new_release_that_finishes_a_stopped_migration_keeps_the_copy_from_before_it(
    host: Path,
):
    set_revisions(host, head="rev_04", current="rev_02")
    add_copy(host, OLD_COPY, "image_tag=sha-older from=rev_01 to=rev_03 state=pending")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert f"Keeping {OLD_COPY}" in completed.stdout
    assert not [call for call in calls(host) if call.startswith("copy ")]
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]
    assert (host / "state" / f"note-{OLD_COPY}").read_text().strip() == (
        "image_tag=sha-older from=rev_01 to=rev_04 state=migrated"
    )
    assert current(host) == "rev_04"


def test_a_copy_of_a_migration_that_never_started_is_replaced(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    add_copy(host, OLD_COPY, "image_tag=sha-older from=rev_01 to=rev_02 state=pending")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert f"Dropped the older copy {OLD_COPY}" in completed.stdout
    assert OLD_COPY not in (host / "state" / "databases").read_text()
    assert databases(host) == ["fermplot", "fermplot_premigration_<time>"]


def test_a_run_that_stopped_after_its_migration_does_not_lend_its_copy_to_the_next_one(
    host: Path,
):
    stopped_after_the_migration = "image_tag=sha-old from=rev_01 to=rev_02 state=pending"
    set_revisions(host, head="rev_02", current="rev_02")
    add_copy(host, OLD_COPY, stopped_after_the_migration)
    note = host / "state" / f"note-{OLD_COPY}"

    rerun = deploy(host)

    assert rerun.returncode == 0, rerun.stderr
    assert f"Marked {OLD_COPY} migrated" in rerun.stdout
    assert note.read_text().strip() == "image_tag=sha-old from=rev_01 to=rev_02 state=migrated"

    note.write_text(f"{stopped_after_the_migration}\n")
    (host / "state" / "head").write_text("rev_03")
    (host / "state" / "running-image").write_text("ghcr.io/sophieships/fermplot/backend:sha-r1\n")

    next_migration = deploy(host)

    assert next_migration.returncode == 0, next_migration.stderr
    assert "Keeping" not in next_migration.stdout
    assert f"Dropped the older copy {OLD_COPY}" in next_migration.stdout
    copy = (host / "state" / "databases").read_text().split()[-1]
    assert copy != OLD_COPY
    assert (host / "state" / f"note-{copy}").read_text().strip() == (
        "image_tag=sha-r1 from=rev_02 to=rev_03 state=migrated"
    )


def test_a_kept_copy_names_the_revision_the_finishing_release_goes_to(host: Path):
    set_revisions(host, head="rev_04", current="rev_02")
    add_copy(host, OLD_COPY, "image_tag=sha-older from=rev_01 to=rev_03 state=pending")
    (host / "state" / "crash-upgrade").write_text("")

    assert deploy(host).returncode == 1

    assert (host / "state" / f"note-{OLD_COPY}").read_text().strip() == (
        "image_tag=sha-older from=rev_01 to=rev_04 state=pending"
    )


def test_a_copy_that_may_not_fit_is_refused_before_anything_stops(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "free-kb").write_text("1535\n")

    completed = deploy(host)

    assert completed.returncode == 1
    assert "1 MB free" in completed.stderr
    assert "under 1.5 times the database's 1 MB" in completed.stderr
    assert "nothing was stopped" in completed.stderr
    assert calls(host) == ["pull", GENERATION, "run alembic heads", "run alembic current"]
    assert running(host) == STACK


def test_free_disk_of_one_and_a_half_databases_is_enough(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "free-kb").write_text("1536\n")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert current(host) == "rev_02"


def test_a_migration_with_no_backend_container_to_name_the_old_tag_is_refused(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "running-image").write_text("")

    completed = deploy(host)

    assert completed.returncode == 1
    assert "nothing was stopped" in completed.stderr
    assert running(host) == STACK
    assert databases(host) == ["fermplot"]


def test_a_service_the_release_dropped_is_stopped_before_the_migration(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "running").write_text("\n".join([*STACK, "retired"]) + "\n")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    at_upgrade = (host / "state" / "running-at-upgrade").read_text().split()
    assert sorted(at_upgrade) == ["db", "frontend", "nginx"]
    assert running(host) == STACK


def test_writer_still_running_refuses_the_migration(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")

    completed = deploy(host, STUB_STUCK="worker")

    assert completed.returncode == 1
    assert "Refusing to migrate while running: worker" in completed.stderr
    assert UPGRADE not in calls(host)
    assert "up -d --wait --remove-orphans" not in calls(host)
    assert current(host) == "rev_01"
    assert databases(host) == ["fermplot"]


def test_stamp_short_of_the_head_keeps_writers_stopped(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / "upgrade-stalls").touch()

    completed = deploy(host)

    assert completed.returncode == 1
    assert "alembic current rev_01 is not the image head rev_02" in completed.stderr
    assert "up -d --wait --remove-orphans" not in calls(host)
    assert running(host) == ["db", "frontend", "nginx"]


def test_empty_database_takes_the_drained_path_without_a_copy(host: Path):
    set_revisions(host, head="rev_01", current="")
    (host / "state" / "running").write_text("")

    completed = deploy(host)

    assert completed.returncode == 0, completed.stderr
    assert calls(host).count(UPGRADE) == 1
    assert current(host) == "rev_01"
    assert running(host) == STACK
    assert databases(host) == ["fermplot"]


@pytest.mark.parametrize(
    ("crash_marker", "rerun_upgrades"),
    [("crash-upgrade", 1), ("crash-up", 0)],
)
def test_rerun_after_a_crash_reaches_the_uninterrupted_end_state(
    host: Path,
    crash_marker: str,
    rerun_upgrades: int,
):
    set_revisions(host, head="rev_02", current="rev_01")
    (host / "state" / crash_marker).touch()

    crashed = deploy(host)
    calls_before_rerun = len(calls(host))
    rerun = deploy(host)

    assert crashed.returncode != 0
    assert rerun.returncode == 0, rerun.stderr
    assert calls(host)[calls_before_rerun:].count(UPGRADE) == rerun_upgrades
    assert current(host) == "rev_02"
    assert running(host) == STACK


@pytest.mark.parametrize(
    ("image", "data_root"),
    [(None, "2"), ("2", None), ("3", "2")],
    ids=["image-predates-the-module", "data-root-unmarked", "generations-differ"],
)
def test_a_data_generation_change_is_refused_before_anything_stops(
    host: Path, image: str | None, data_root: str | None
):
    set_revisions(host, head="rev_02", current="rev_01")
    if image is not None:
        (host / "state" / "generation").write_text(f"{image}\n")
    if data_root is not None:
        (host / "data" / "data-generation").write_text(f"{data_root}\n")

    completed = deploy(host)

    assert completed.returncode == 1
    assert f"image reads data generation {image or 1}" in completed.stderr
    assert f"data root holds generation {data_root or 1}" in completed.stderr
    assert calls(host) == ["pull", GENERATION]
    assert running(host) == STACK


def test_matching_generation_deploys_from_the_named_env_file(host: Path):
    set_revisions(host, head="rev_01", current="rev_01")
    slot = host / "slot"
    slot.mkdir()
    (slot / "data-generation").write_text("2\n")
    (host / "deploy" / ".env.next").write_text(f"FERMPLOT_DATA_ROOT={slot}\n")
    (host / "state" / "generation").write_text("2\n")

    completed = deploy(host, FERMPLOT_ENV_FILE=".env.next")

    assert completed.returncode == 0, completed.stderr
    assert "Image data generation: 2; data root: 2" in completed.stdout
    assert calls(host)[-1] == "up -d --wait --remove-orphans"


def test_skip_pull_deploys_from_the_images_on_the_box(host: Path):
    set_revisions(host, head="rev_01", current="rev_01")

    completed = deploy(host, FERMPLOT_SKIP_PULL="1")

    assert completed.returncode == 0, completed.stderr
    assert calls(host) == [
        GENERATION,
        "run alembic heads",
        "run alembic current",
        "up -d --wait --remove-orphans",
    ]


def test_pinned_digests_point_the_tag_at_each_build_and_pull_nothing(host: Path):
    set_revisions(host, head="rev_01", current="rev_01")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-old\n")
    pinned = registry_digest("sha-older")

    completed = deploy(host, FERMPLOT_IMAGE_DIGESTS=pinned)

    assert completed.returncode == 0, completed.stderr
    assert calls(host) == [
        f"tag {pinned} ghcr.io/sophieships/fermplot/backend:sha-old",
        GENERATION,
        "run alembic heads",
        "run alembic current",
        "up -d --wait --remove-orphans",
    ]


@pytest.mark.parametrize(
    ("pinned", "pruned", "reason"),
    [
        (registry_digest("sha-old"), registry_digest("sha-old"), "is not on the box"),
        (
            "ghcr.io/sophieships/fermplot/frontend@sha256:" + "a" * 64,
            "",
            "names no digest of ghcr.io/sophieships/fermplot/backend:sha-old",
        ),
    ],
    ids=["pruned", "other-image"],
)
def test_a_pinned_digest_the_box_cannot_deploy_is_refused_before_anything_stops(
    host: Path, pinned: str, pruned: str, reason: str
):
    set_revisions(host, head="rev_01", current="rev_01")
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-old\n")
    (host / "state" / "pruned").write_text(f"{pruned}\n")

    completed = deploy(host, FERMPLOT_IMAGE_DIGESTS=pinned)

    assert completed.returncode == 1
    assert reason in completed.stderr
    assert calls(host) == []
    assert running(host) == STACK


def test_image_digests_prints_the_registry_digest_of_each_image_of_the_tag(host: Path):
    with (host / "deploy" / ".env.prod").open("a") as env_file:
        env_file.write("IMAGE_TAG=sha-old\n")

    named = deploy(host, "--image-digests", "sha-new")
    live = deploy(host, "--image-digests")
    (host / "state" / "pruned").write_text("ghcr.io/sophieships/fermplot/backend:sha-old\n")
    pruned = deploy(host, "--image-digests")

    assert named.stdout == f"{registry_digest('sha-new')}\n"
    assert live.stdout == f"{registry_digest('sha-old')}\n"
    assert pruned.returncode == 1
    assert "has no registry digest on this box" in pruned.stderr
    assert calls(host) == []


def test_image_generation_prints_the_release_generation_and_changes_nothing(host: Path):
    (host / "state" / "generation").write_text("2\n")
    (host / "data" / "data-generation").write_text("1\n")

    completed = deploy(host, "--image-generation")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "2\n"
    assert calls(host) == ["pull", GENERATION]
    assert running(host) == STACK


@pytest.mark.parametrize(
    ("head", "current", "image_generation", "kind"),
    [
        ("rev_01", "rev_01", None, "code-only"),
        ("rev_02", "rev_01", None, "migration"),
        ("rev_01", "", None, "migration"),
        ("rev_01", "rev_02", None, "behind"),
        ("rev_01", "rev_01", "2", "rebuild"),
    ],
)
def test_classify_names_the_release_kind_and_changes_nothing(
    host: Path, head: str, current: str, image_generation: str | None, kind: str
):
    set_revisions(host, head=head, current=current)
    if image_generation is not None:
        (host / "state" / "generation").write_text(f"{image_generation}\n")

    completed = deploy(host, "--classify")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines()[-1] == kind
    assert calls(host)[0] == "pull backend"
    assert not {call.split()[0] for call in calls(host)} - {"pull", "run"}
    assert UPGRADE not in calls(host)
    assert running(host) == STACK
    assert databases(host) == ["fermplot"]


def test_classify_reads_the_named_tag_and_leaves_the_env_file_alone(host: Path):
    set_revisions(host, head="rev_01", current="rev_01")
    (host / "state" / "head-sha-new").write_text("rev_02")
    env_file = host / "deploy" / ".env.prod"
    before = env_file.read_text()

    named = deploy(host, "--classify", "sha-new")
    live = deploy(host, "--classify")

    assert named.stdout.splitlines()[-1] == "migration"
    assert live.stdout.splitlines()[-1] == "code-only"
    assert env_file.read_text() == before


def test_an_unknown_argument_is_refused_before_anything_runs(host: Path):
    set_revisions(host, head="rev_02", current="rev_01")

    completed = deploy(host, "--clasify")

    assert completed.returncode == 1
    assert "usage: deploy.sh" in completed.stderr
    assert calls(host) == []
