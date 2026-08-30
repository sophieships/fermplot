"""Acceptance tests for fixed demo bootstrap and reset recipes."""

from __future__ import annotations

import os
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.seeds.runner import seed_metrics
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditAction,
    AuditLog,
    CorpusLoad,
    DataSource,
    Role,
    Run,
    TargetType,
    User,
    Workspace,
    WorkspaceMembership,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from scripts.synth_data import demo_bootstrap
from scripts.synth_data.demo_bootstrap import bootstrap_profile
from scripts.synth_data.demo_data import (
    require_demo_environment,
    require_demo_target,
)
from scripts.synth_data.demo_recipes import (
    SAMPLE_DATA_DIR,
    SANDBOX_FIXTURES,
    SANDBOX_MANIFEST,
    build_sandbox_manifest,
)
from scripts.synth_data.load_corpus import load_corpus, read_manifest
from scripts.synth_data.demo_reset import (
    _workspace_orphan_directories,
    reset_workspace,
)
from app.db.corpus.workspace_lock import workspace_corpus_lock


def test_checked_in_sandbox_manifest_is_reproducible(tmp_path):
    """The exact eight-run adapter stays byte-identical to its source inventory."""
    regenerated = tmp_path / "sandbox_manifest.jsonl"

    manifests = build_sandbox_manifest(regenerated)

    assert len(manifests) == 8
    assert regenerated.read_bytes() == SANDBOX_MANIFEST.read_bytes()
    assert [manifest.corpus_run_key for manifest in manifests] == [
        f"sandbox:{index:04d}" for index in range(1, 9)
    ]
    assert [manifest.run_name for manifest in manifests] == [
        "synthetic_data_01",
        "run_1001_clean",
        "run_1002_do_probe_spike",
        "run_1003_ph_probe_flatline",
        "run_1004_temp_warmup",
        "run_1005_negative_glucose",
        "run_1006_range_excursion",
        "run_1007_dropout",
    ]
    assert [manifest.seed for manifest in manifests] == [
        1,
        1001,
        1002,
        1003,
        1004,
        1005,
        1006,
        1007,
    ]
    assert len({manifest.csv_sha256 for manifest in manifests}) == 8


def test_demo_commands_require_development_environment(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    with pytest.raises(RuntimeError, match="ENV=development"):
        require_demo_environment()

    monkeypatch.setenv("ENV", "development")
    require_demo_environment()


def test_demo_profiles_are_fixed_to_stable_active_workspaces():
    sandbox = Workspace(
        id=DEVELOPMENT_SANDBOX_ID,
        slug="development-sandbox",
        status="active",
    )
    company = Workspace(
        id=COMPANY_HISTORY_ID,
        slug="fictional-company-history",
        status="active",
    )

    require_demo_target(sandbox, profile="sandbox")
    require_demo_target(company, profile="company-preview")
    require_demo_target(company, profile="company-full")

    with pytest.raises(ValueError, match="cannot target"):
        require_demo_target(company, profile="sandbox")
    with pytest.raises(ValueError, match="stable seeded"):
        require_demo_target(
            Workspace(slug="legacy-quarantine", status="active"),
        )
    sandbox.status = "archived"
    with pytest.raises(ValueError, match="must be active"):
        require_demo_target(sandbox)


def test_full_profile_dry_run_reports_generation_without_writing(monkeypatch, tmp_path):
    """An absent full corpus dry-run checks policy but creates no artifacts."""
    full_dir = tmp_path / "company_history_1k"
    checked = []
    monkeypatch.setattr(demo_bootstrap, "FULL_CORPUS_DIR", full_dir)
    monkeypatch.setattr(demo_bootstrap, "FULL_MANIFEST", full_dir / "manifest.jsonl")
    monkeypatch.setitem(
        demo_bootstrap.PROFILE_MANIFESTS,
        "company-full",
        full_dir / "manifest.jsonl",
    )
    monkeypatch.setattr(
        demo_bootstrap,
        "_require_ignored_full_corpus_path",
        lambda: checked.append(True),
    )
    monkeypatch.setattr(
        demo_bootstrap,
        "simulate_campaign",
        lambda *args, **kwargs: pytest.fail("dry-run generated artifacts"),
    )

    summary = bootstrap_profile(
        SimpleNamespace(),
        profile="company-full",
        workspace=SimpleNamespace(),
        actor="acceptance-test",
        dry_run=True,
    )

    assert summary is None
    assert checked == [True]
    assert not full_dir.exists()


def test_full_profile_generation_is_forced_to_ignored_root(monkeypatch, tmp_path):
    """The expensive generator cannot be redirected into a tracked path."""
    full_dir = tmp_path / "company_history_1k"
    manifest_path = full_dir / "manifest.jsonl"
    generated_at = []
    sentinel = object()
    monkeypatch.setattr(demo_bootstrap, "FULL_CORPUS_DIR", full_dir)
    monkeypatch.setattr(demo_bootstrap, "FULL_MANIFEST", manifest_path)
    monkeypatch.setitem(
        demo_bootstrap.PROFILE_MANIFESTS,
        "company-full",
        manifest_path,
    )
    monkeypatch.setattr(demo_bootstrap, "_require_ignored_full_corpus_path", lambda: None)

    def generate(campaign, recipe, output_path):
        generated_at.append(output_path)
        output_path.mkdir(parents=True)
        manifest_path.write_text("generated")

    monkeypatch.setattr(demo_bootstrap, "simulate_campaign", generate)
    monkeypatch.setattr(demo_bootstrap, "load_corpus", lambda *args, **kwargs: sentinel)

    result = bootstrap_profile(
        SimpleNamespace(),
        profile="company-full",
        workspace=SimpleNamespace(),
        actor="acceptance-test",
    )

    assert result is sentinel
    assert generated_at == [full_dir]


def test_repository_full_corpus_root_is_ignored():
    """The checked-in ignore policy protects generated company-scale artifacts."""
    demo_bootstrap._require_ignored_full_corpus_path()


def test_company_bootstrap_refuses_nonignored_root(monkeypatch, tmp_path):
    """A caller cannot weaken the generated-corpus git safety boundary."""
    monkeypatch.setattr(demo_bootstrap, "FULL_CORPUS_DIR", tmp_path / "tracked-output")

    with pytest.raises(RuntimeError, match="is not ignored by git"):
        demo_bootstrap._require_ignored_full_corpus_path()


def test_orphan_marker_must_match_its_directory(tmp_path):
    """A forged or stale marker cannot authorize deletion of another path."""
    workspace_id = uuid4()
    directory = tmp_path / str(uuid4())
    directory.mkdir()
    (directory / ".fermplot-source.json").write_text(
        json.dumps(
            {
                "workspace_id": str(workspace_id),
                "data_source_id": str(uuid4()),
            }
        )
    )

    assert _workspace_orphan_directories(tmp_path, workspace_id) == set()


@pytest.mark.integration
def test_reset_waits_for_active_workspace_corpus_lock(requires_postgres):
    engine = create_engine(os.environ["DATABASE_URL"])
    session_factory = sessionmaker(bind=engine)
    owner = session_factory()
    workspace = Workspace(slug="serialized-reset", name="Serialized", status="active")
    owner.add(workspace)
    owner.commit()
    target = SimpleNamespace(id=workspace.id, slug=workspace.slug)
    started = threading.Event()

    def inventory_after_lock():
        worker = session_factory()
        try:
            started.set()
            return reset_workspace(
                worker,
                workspace=target,
                confirmation=None,
                dry_run=True,
            )
        finally:
            worker.close()

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            with workspace_corpus_lock(owner, workspace.id):
                future = executor.submit(inventory_after_lock)
                assert started.wait(timeout=1)
                time.sleep(0.1)
                assert not future.done()
            assert future.result(timeout=2).workspace_id == target.id
    finally:
        owner.close()
        engine.dispose()


MINI_SANDBOX_FIXTURES = (
    # One clean run and one pathology so the small corpus still carries multiple
    # metrics, raw/normalized/curated rows, phases, events, retained files, and
    # an anomaly. Chosen from the checked-in adapter list so the mini corpus can
    # never drift from what the sandbox profile itself loads.
    SANDBOX_FIXTURES[1],
    SANDBOX_FIXTURES[2],
)
MINI_SANDBOX_CORPUS_NAME = "development_sandbox_mini"


def _mini_sandbox_manifest(tmp_path):
    """Build a two-run sandbox corpus under ``tmp_path`` with the real adapter."""
    corpus_dir = tmp_path / "mini-sandbox"
    for fixture in MINI_SANDBOX_FIXTURES:
        for relative in (fixture.csv_path, fixture.truth_path):
            if relative is None:
                continue
            target = corpus_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((SAMPLE_DATA_DIR / relative).read_bytes())
    manifest_path = corpus_dir / "manifest.jsonl"
    build_sandbox_manifest(
        manifest_path,
        fixtures=MINI_SANDBOX_FIXTURES,
        corpus_name=MINI_SANDBOX_CORPUS_NAME,
        sample_data_dir=corpus_dir,
    )
    return manifest_path


def _expected_reset_counts(manifest_path):
    entries = read_manifest(manifest_path)
    measurements = sum(entry["expected_measurement_count"] for entry in entries)
    return {
        "runs": len(entries),
        "ingestion_jobs": len(entries),
        "run_events": sum(len(entry["events"]) for entry in entries),
        "process_phases": sum(len(entry["phases"]) for entry in entries),
        "measurements_raw": measurements,
        "measurements_normalized": measurements,
        "measurements": measurements,
    }


def _assert_reset_bootstrap_cycle(db, *, workspace, load, expected_counts, retained_root):
    """Prove one confirmed reset/bootstrap cycle keeps identity and audit rows.

    Shared by the ordinary two-run lifecycle test and the production-sized
    scale scenario so the two can never assert different contracts; ``load``
    performs one corpus load into ``workspace`` and returns its summary.
    """
    run_count = expected_counts["runs"]
    role = db.query(Role).filter(Role.name == "scientist").one()
    user = User(
        email=f"{workspace.slug}@example.test",
        display_name=workspace.name,
    )
    db.add(user)
    db.flush()
    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        role_id=role.id,
        user_id=user.id,
    )
    db.add(membership)
    log_event(
        db,
        ctx=AuditContext.test(),
        action=AuditAction.CREATE,
        target_type=TargetType.RUN,
        target_id=f"{workspace.slug}-sentinel",
        workspace_id=workspace.id,
    )
    db.commit()
    identity_ids = (workspace.id, role.id, user.id, membership.id)

    first = load()
    assert first is not None
    assert first.created == run_count
    assert first.failed == 0
    assert db.query(Run).filter(Run.workspace_id == workspace.id).count() == run_count
    assert (
        db.query(DataSource).filter(DataSource.workspace_id == workspace.id).count() == run_count
    )
    audit_count_before_reset = (
        db.query(AuditLog).filter(AuditLog.workspace_id == workspace.id).count()
    )

    dry_run = reset_workspace(
        db,
        workspace=workspace,
        confirmation=None,
        dry_run=True,
        storage_root=retained_root,
    )
    for name, count in expected_counts.items():
        assert dry_run.counts[name] == count, name
    assert dry_run.counts["metric_mappings"] > 0
    assert db.query(Run).filter(Run.workspace_id == workspace.id).count() == run_count
    with pytest.raises(ValueError, match=f"RESET {workspace.slug}"):
        reset_workspace(
            db,
            workspace=workspace,
            confirmation="RESET wrong-workspace",
            storage_root=retained_root,
        )

    inventory = reset_workspace(
        db,
        workspace=workspace,
        confirmation=f"RESET {workspace.slug}",
        storage_root=retained_root,
    )

    assert inventory.counts["runs"] == run_count
    assert inventory.counts["corpus_loads"] == 1
    assert inventory.removed_directories == run_count
    assert inventory.cleanup_errors == []
    assert db.query(Run).filter(Run.workspace_id == workspace.id).count() == 0
    assert db.query(CorpusLoad).filter(CorpusLoad.workspace_id == workspace.id).count() == 0
    assert db.get(Workspace, identity_ids[0]) is not None
    assert db.get(Role, identity_ids[1]) is not None
    assert db.get(User, identity_ids[2]) is not None
    assert db.get(WorkspaceMembership, identity_ids[3]) is not None
    assert inventory.audit_count == audit_count_before_reset
    assert (
        db.query(AuditLog).filter(AuditLog.workspace_id == workspace.id).count()
        == audit_count_before_reset
    )

    second = load()
    assert second is not None
    assert second.created == run_count
    assert second.failed == 0
    assert db.query(Run).filter(Run.workspace_id == workspace.id).count() == run_count
    assert (
        db.query(DataSource).filter(DataSource.workspace_id == workspace.id).count() == run_count
    )
    assert len(list(retained_root.glob("*/.fermplot-source.json"))) == run_count


@pytest.mark.integration
def test_sandbox_reset_bootstrap_cycle_preserves_identity_and_audit(
    requires_postgres,
    tmp_path,
):
    """Confirmed reset is reproducible and leaves access/audit identity intact.

    Runs against the deterministic two-run mini sandbox so the lifecycle
    contract stays in the per-change integration gate; the production-sized
    eight-run scenario is ``test_sandbox_scale_reset_bootstrap_cycle`` under
    ``make ci-scale``.
    """
    manifest_path = _mini_sandbox_manifest(tmp_path)
    expected_counts = _expected_reset_counts(manifest_path)
    assert expected_counts["runs"] == 2
    assert {fixture.anomaly_profile for fixture in MINI_SANDBOX_FIXTURES} == {
        "normal",
        "pathology",
    }
    engine = create_engine(os.environ["DATABASE_URL"])
    db = sessionmaker(bind=engine)()
    try:
        seed_metrics(db)
        workspace = Workspace(slug="sandbox-cycle", name="Sandbox Cycle", status="active")
        db.add(workspace)
        db.commit()
        _assert_reset_bootstrap_cycle(
            db,
            workspace=workspace,
            load=lambda: load_corpus(
                db,
                manifest_path,
                workspace=workspace,
                actor="acceptance-test",
                storage_root=tmp_path / "retained",
            ),
            expected_counts=expected_counts,
            retained_root=tmp_path / "retained",
        )
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
@pytest.mark.scale
def test_sandbox_scale_reset_bootstrap_cycle_preserves_identity_and_audit(
    requires_postgres,
    tmp_path,
):
    """The shipped eight-run sandbox profile survives a full reset/bootstrap cycle.

    Volume, not semantics, is under test here: the checked-in profile loads
    52,667 measurements into each layer, and this is the only case that proves
    the production-sized inventory, reset, retained-file cleanup, and repeat
    load at that size. The lifecycle assertions are the same helper the mini
    test runs on every change.
    """
    expected_counts = _expected_reset_counts(SANDBOX_MANIFEST)
    assert expected_counts["runs"] == 8
    assert expected_counts["measurements"] == 52667
    engine = create_engine(os.environ["DATABASE_URL"])
    db = sessionmaker(bind=engine)()
    try:
        seed_metrics(db)
        workspace = Workspace(slug="sandbox-scale", name="Sandbox Scale", status="active")
        db.add(workspace)
        db.commit()
        _assert_reset_bootstrap_cycle(
            db,
            workspace=workspace,
            load=lambda: bootstrap_profile(
                db,
                profile="sandbox",
                workspace=workspace,
                actor="acceptance-test",
                storage_root=tmp_path / "retained",
            ),
            expected_counts=expected_counts,
            retained_root=tmp_path / "retained",
        )
    finally:
        db.close()
        engine.dispose()
