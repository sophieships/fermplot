"""Verify when the development preview refresh replaces or preserves an old load."""

from __future__ import annotations

import sys

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.db.corpus.loader import read_manifest
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, COMPANY_SCIENTIST_USER_ID
from app.models.domain import (
    CorpusLoad,
    DataSource,
    ExperimentReferenceRun,
    MeasurementChannel,
    MeasurementType,
    Note,
    ReferenceMember,
    Run,
    UploadedFile,
    Workspace,
)
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.audit_context import AuditContext
from app.services.retained_storage import RetainedStorageError
from app.services.run_volume_sources import read_volume_source, record_volume_source
from scripts.synth_data import demo_bootstrap
from scripts.synth_data.demo_bootstrap import bootstrap_profile
from scripts.synth_data.demo_data import main
from tests.corpus_loader_fixtures import _one_entry_manifest, adopt_corpus_gas_units
from tests.planning_fixtures import _create
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture


def _preview_cli(monkeypatch, db, workspace, manifest, retained):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(retained))
    monkeypatch.setitem(demo_bootstrap.PROFILE_MANIFESTS, "company-preview", manifest)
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


@pytest.mark.integration
def test_preview_bootstrap_refreshes_only_its_own_runs(
    development_db, guarded_database, tmp_path, monkeypatch, capsys
):
    adopt_corpus_gas_units()
    db = development_db
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.begin() as connection:
            # A restored database can check the acquisition cascade before the source cascade.
            connection.execute(
                text("""
                ALTER TABLE data_sources
                DROP CONSTRAINT data_sources_run_id_fkey,
                ADD CONSTRAINT data_sources_run_id_fkey
                    FOREIGN KEY (run_id, workspace_id) REFERENCES runs (id, workspace_id)
                    ON DELETE CASCADE
            """)
            )
    finally:
        owner.dispose()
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
    channel_id = db.scalar(
        select(MeasurementChannel.id)
        .join(DataSource, DataSource.id == MeasurementChannel.data_source_id)
        .where(DataSource.run_id == old_run_id)
        .limit(1)
    )
    assert channel_id is not None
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
    shared_source = DataSource(
        workspace_id=workspace.id,
        run_id=hand_run.id,
        uploaded_file_id=shared.id,
        source_type="csv_upload",
        source_name=shared.filename,
    )
    db.add_all([hand_source, shared_source])
    db.flush()
    (hand_channel,) = establish_scientific_read_fixture(db, readings=[reading])
    db.commit()
    hand_id, hand_channel_id, hand_source_id = hand_run.id, hand_channel.id, hand_source.id
    shared_source_id, shared_file_id = shared_source.id, shared.id

    _preview_cli(monkeypatch, db, workspace, regenerated, retained)
    with monkeypatch.context() as dry_run:
        dry_run.setattr(sys, "argv", [*sys.argv, "--dry-run"])
        main()

    assert "validated company_history_preview" in capsys.readouterr().out
    assert db.get(Run, old_run_id) is not None
    assert db.get(MeasurementChannel, channel_id) is not None
    assert db.scalars(select(CorpusLoad.corpus_fingerprint)).one() == first.corpus_fingerprint

    def refuse_pinned_paths(*args, **kwargs):
        raise RetainedStorageError("retained_evidence_pinned")

    with monkeypatch.context() as pinned:
        pinned.setattr(
            "app.db.corpus.preview_purge.assert_retained_paths_unpinned", refuse_pinned_paths
        )
        main()

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert "retained_evidence_pinned data_sources ids=" in lines[0]
    assert first.corpus_fingerprint in lines[0]
    assert read_manifest(regenerated)[0]["corpus_fingerprint"] in lines[0]
    assert db.scalars(select(CorpusLoad.corpus_fingerprint)).one() == first.corpus_fingerprint

    main()

    db.expire_all()
    runs = db.scalars(select(Run).where(Run.workspace_id == workspace.id).order_by(Run.name)).all()
    assert [run.name for run in runs] == ["Hand uploaded", "Regenerated preview"]
    assert runs[0].id == hand_id
    assert db.get(Run, old_run_id) is None
    assert db.get(MeasurementChannel, channel_id) is None
    assert not db.scalars(
        select(MeasurementChannel.id).where(MeasurementChannel.run_id == old_run_id)
    ).first()
    assert not db.scalars(select(DataSource.id).where(DataSource.run_id == old_run_id)).first()
    assert not db.scalars(select(UploadedFile.id).where(UploadedFile.id.in_(old_upload_ids))).all()
    kept = db.get_one(MeasurementChannel, hand_channel_id)
    assert (kept.run_id, kept.value) == (hand_id, [6.75])
    assert db.get_one(DataSource, hand_source_id).uploaded_file_id == hand_file.id
    assert hand_path.read_text() == "Time (h),pH\n0,6.75\n"
    assert db.get_one(DataSource, shared_source_id).uploaded_file_id == shared_file_id
    assert shared_path.read_bytes() == shared_bytes
    new_run_id = runs[1].id
    assert db.scalars(
        select(MeasurementChannel.id).where(MeasurementChannel.run_id == new_run_id)
    ).first()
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

    metric_id = db.scalars(
        select(MeasurementType.id).where(MeasurementType.code == "vessel_volume")
    ).one()
    record_volume_source(
        db,
        db.get_one(Run, new_run_id),
        RunVolumeSourceDeclare(source="controller", metric_id=metric_id),
        AuditContext(actor_name="Scientist", source="test", principal_id=COMPANY_SCIENTIST_USER_ID),
    )
    db.commit()
    _preview_cli(monkeypatch, db, workspace, original, retained)
    main()

    assert "blocked by run_volume_sources" in capsys.readouterr().err
    volume = read_volume_source(db, workspace.id, new_run_id).volume_source
    assert volume is not None and volume.source == "controller"


@pytest.mark.integration
@pytest.mark.parametrize("dependency", [ExperimentReferenceRun, Note, ReferenceMember])
def test_preview_bootstrap_keeps_a_run_with_a_dependency(
    development_db, tmp_path, monkeypatch, capsys, api_client, principal_factory, dependency
):
    adopt_corpus_gas_units()
    db = development_db
    workspace = db.get_one(Workspace, COMPANY_HISTORY_ID)
    retained = tmp_path / "retained"
    original = _one_entry_manifest(tmp_path / "original", corpus_name="company_history_preview")
    regenerated = _one_entry_manifest(
        tmp_path / "regenerated", corpus_name="company_history_preview", appended_newlines=1
    )
    monkeypatch.setitem(demo_bootstrap.PROFILE_MANIFESTS, "company-preview", original)
    first = bootstrap_profile(
        db, profile="company-preview", workspace=workspace, actor="initial", storage_root=retained
    )
    assert first is not None and first.created == 1
    run_id = db.scalars(select(Run.id).where(Run.workspace_id == workspace.id)).one()
    actor = principal_factory(
        "scientist",
        id=COMPANY_SCIENTIST_USER_ID,
        principal_type="user",
        roles=["scientist"],
        workspace_id=workspace.id,
        workspace_slug=workspace.slug,
        workspace_name=workspace.name,
    )
    client = api_client(principal=actor)
    if dependency is ReferenceMember:
        referenced = client.post(
            "/api/reference-sets",
            json={"name": "Weekly", "run_ids": [str(run_id)]},
            headers={"Idempotency-Key": "preview-reference-set"},
        )
    elif dependency is Note:
        channel = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
        ).first()
        referenced = client.post(
            f"/api/notes/run/{run_id}",
            json={
                "text": "Check sample",
                "point": {
                    "data_source_id": str(channel.data_source_id),
                    "column_name": channel.column_name,
                    "row_index": channel.row_index[0],
                },
            },
            headers={"Idempotency-Key": "preview-pin"},
        )
    else:
        created = _create(client)
        assert created.status_code == 201, created.text
        experiment_id = created.json()["result"]["id"]
        url = f"/api/experiments/{experiment_id}"
        referenced = client.post(
            f"{url}/reference-runs",
            json={"run_id": str(run_id), "label": "Hand-picked reference", "position": 1},
            headers={
                "Idempotency-Key": "preview-reference",
                "If-Match": client.get(url).headers["ETag"],
            },
        )
    if dependency is ReferenceMember:
        assert referenced.status_code == 201, referenced.text
        reference_id = referenced.json()["result"]["id"]
    else:
        assert referenced.status_code == 200, referenced.text
        reference_id = db.scalars(select(dependency.id)).one()
    _preview_cli(monkeypatch, db, workspace, regenerated, retained)
    capsys.readouterr()

    main()

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert f"{dependency.__tablename__} ids={reference_id}" in lines[0]
    assert first.corpus_fingerprint in lines[0]
    assert read_manifest(regenerated)[0]["corpus_fingerprint"] in lines[0]
    db.expire_all()
    assert db.scalars(select(Run.id).where(Run.workspace_id == workspace.id)).one() == run_id
    if dependency is ReferenceMember:
        [saved] = client.get("/api/reference-sets").json()
        assert saved["run_ids"] == [str(run_id)]
    else:
        assert db.get_one(dependency, reference_id).run_id == run_id
    assert db.scalars(select(CorpusLoad.corpus_fingerprint)).one() == first.corpus_fingerprint
