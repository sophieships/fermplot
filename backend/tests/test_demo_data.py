"""Acceptance tests for fixed demo bootstrap and reset recipes."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.seeds.runner import seed_metrics
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditAction,
    AuditLog,
    CorpusLoad,
    DataSource,
    Measurement,
    MeasurementType,
    Role,
    Run,
    TargetType,
    UploadedFile,
    User,
    Workspace,
    WorkspaceMembership,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from scripts.synth_data import demo_bootstrap
from scripts.synth_data.demo_bootstrap import bootstrap_profile
from scripts.synth_data.demo_data import (
    main,
    require_demo_environment,
    require_demo_target,
)
from scripts.synth_data.demo_recipes import (
    SAMPLE_DATA_DIR,
    SANDBOX_FIXTURES,
    SANDBOX_MANIFEST,
    build_sandbox_manifest,
)
from scripts.synth_data.demo_reset import reset_workspace
from scripts.synth_data.load_corpus import load_corpus, read_manifest
from tests.corpus_loader_fixtures import _one_entry_manifest
from tests.scientific_read_fixtures import curated_measurement


@pytest.mark.integration
@pytest.mark.core
def test_preview_bootstrap_refreshes_only_its_own_runs(
    development_db, tmp_path, monkeypatch, capsys
):
    db = development_db
    workspace = db.get_one(Workspace, COMPANY_HISTORY_ID)
    corpus_name = "company_history_preview"
    original = _one_entry_manifest(tmp_path / "original", corpus_name=corpus_name)
    regenerated = _one_entry_manifest(
        tmp_path / "regenerated",
        corpus_name=corpus_name,
        changes={"generator_revision": "refresh-test", "run_name": "Regenerated preview"},
    )
    retained = tmp_path / "retained"
    monkeypatch.setitem(demo_bootstrap.PROFILE_MANIFESTS, "company-preview", original)
    first = bootstrap_profile(
        db, profile="company-preview", workspace=workspace, actor="initial", storage_root=retained
    )
    assert first is not None
    assert first.created == 1
    old_run_id = db.scalars(select(Run.id).where(Run.workspace_id == workspace.id)).one()
    old_uploads = db.scalars(
        select(UploadedFile)
        .join(DataSource, DataSource.uploaded_file_id == UploadedFile.id)
        .where(DataSource.run_id == old_run_id)
    ).all()
    shared, *exclusive = sorted(old_uploads, key=lambda upload: upload.filename)
    old_upload_ids = [upload.id for upload in exclusive]
    assert old_upload_ids
    shared_path = retained / shared.file_path
    shared_bytes = shared_path.read_bytes()

    hand_run = Run(workspace_id=workspace.id, name="Hand uploaded", status="draft", timezone="UTC")
    hand_path = retained / "manual.csv"
    hand_path.write_text("Time (h),pH\n0,6.75\n")
    hand_file = UploadedFile(
        workspace_id=workspace.id,
        filename=hand_path.name,
        file_path=hand_path.name,
        file_size=hand_path.stat().st_size,
    )
    db.add_all([hand_run, hand_file])
    db.flush()
    hand_source = DataSource(
        workspace_id=workspace.id,
        run_id=hand_run.id,
        uploaded_file_id=hand_file.id,
        source_type="csv_upload",
        source_name=hand_path.name,
    )
    ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
    reading = curated_measurement(hand_run, ph, time_hours=0, value=6.75, quality="good")
    reading.file_id = hand_file.id
    shared_source = DataSource(
        workspace_id=workspace.id,
        run_id=hand_run.id,
        uploaded_file_id=shared.id,
        source_type="csv_upload",
        source_name=shared.filename,
    )
    db.add_all([hand_source, shared_source, reading])
    db.commit()
    hand_id, hand_reading_id, hand_source_id = hand_run.id, reading.id, hand_source.id
    shared_source_id, shared_file_id = shared_source.id, shared.id

    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(retained))
    monkeypatch.setitem(demo_bootstrap.PROFILE_MANIFESTS, "company-preview", regenerated)
    monkeypatch.setattr("app.db.database.SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "demo_data",
            "bootstrap",
            "--profile",
            "company-preview",
            "--workspace",
            workspace.slug,
            "--actor",
            "startup",
        ],
    )

    main()

    db.expire_all()
    runs = db.scalars(select(Run).where(Run.workspace_id == workspace.id).order_by(Run.name)).all()
    assert [run.name for run in runs] == ["Hand uploaded", "Regenerated preview"]
    assert runs[0].id == hand_id
    assert db.get(Run, old_run_id) is None
    assert not db.scalars(select(Measurement.id).where(Measurement.run_id == old_run_id)).first()
    assert not db.scalars(select(DataSource.id).where(DataSource.run_id == old_run_id)).first()
    assert not db.scalars(select(UploadedFile.id).where(UploadedFile.id.in_(old_upload_ids))).all()
    kept = db.get_one(Measurement, hand_reading_id)
    assert (kept.run_id, kept.value_numeric) == (hand_id, 6.75)
    assert db.get_one(DataSource, hand_source_id).uploaded_file_id == kept.file_id
    assert hand_path.read_text() == "Time (h),pH\n0,6.75\n"
    assert db.get_one(DataSource, shared_source_id).uploaded_file_id == shared_file_id
    assert shared_path.read_bytes() == shared_bytes
    new_run_id = runs[1].id
    assert db.scalars(select(Measurement.id).where(Measurement.run_id == new_run_id)).first()
    ledger = db.scalars(select(CorpusLoad).where(CorpusLoad.workspace_id == workspace.id)).one()
    assert ledger.corpus_fingerprint != first.corpus_fingerprint
    assert (
        f"from fingerprint {first.corpus_fingerprint} to {ledger.corpus_fingerprint}"
        in capsys.readouterr().out
    )
    completed = ledger.completed_at

    main()

    assert "created=0 adopted=0 skipped=1 failed=0" in capsys.readouterr().out
    db.refresh(ledger)
    assert ledger.completed_at == completed
    assert set(db.scalars(select(Run.id).where(Run.workspace_id == workspace.id))) == {
        hand_id,
        new_run_id,
    }


def test_checked_in_sandbox_manifest_is_reproducible(tmp_path):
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
    demo_bootstrap._require_ignored_full_corpus_path()


def test_company_bootstrap_refuses_nonignored_root(monkeypatch, tmp_path):
    monkeypatch.setattr(demo_bootstrap, "FULL_CORPUS_DIR", tmp_path / "tracked-output")

    with pytest.raises(RuntimeError, match="is not ignored by git"):
        demo_bootstrap._require_ignored_full_corpus_path()


MINI_SANDBOX_FIXTURES = (
    # One clean run and one pathology, taken from the checked-in adapter list so the mini
    # corpus cannot drift from what the sandbox profile loads.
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
    """Prove one confirmed reset/bootstrap cycle keeps identity and audit rows."""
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
        db.query(DataSource)
        .filter(DataSource.workspace_id == workspace.id, DataSource.source_kind == "timeseries")
        .count()
        == run_count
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
        db.query(DataSource)
        .filter(DataSource.workspace_id == workspace.id, DataSource.source_kind == "timeseries")
        .count()
        == run_count
    )
    assert len(list(retained_root.glob("*/.fermplot-source.json"))) == run_count


@pytest.mark.integration
def test_sandbox_reset_bootstrap_cycle_preserves_identity_and_audit(
    requires_postgres,
    tmp_path,
):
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
    """Volume, not semantics: the only case that loads the 52,667-measurement profile (ci-scale)."""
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
