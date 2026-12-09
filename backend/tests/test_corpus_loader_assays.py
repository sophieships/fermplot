"""A corpus run's assays are an assay upload of their own, on assay acquisitions."""

import hashlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.corpus.loader import load_corpus
from app.models.domain import (
    Acquisition,
    AcquisitionSourceSegment,
    AssayResult,
    AuditLog,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementRaw,
    MeasurementType,
    Run,
    Sample,
    UploadedFile,
)
from app.services.upload_storage import resolve_upload_path
from tests.corpus_loader_fixtures import _one_entry_manifest, _seed_workspace, _source_kinds


@pytest.mark.integration
def test_loaded_assays_are_an_audited_assay_upload_of_the_run(guarded_database, tmp_path):
    engine = create_engine(guarded_database.database_url)
    db = sessionmaker(bind=engine)()
    try:
        workspace = _seed_workspace(db, "assay-upload")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")

        result = load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test")

        assert result.created == 1, result.errors
        run = db.query(Run).one()
        source = db.query(DataSource).filter_by(source_kind="assay").one()
        assert source.run_id == run.id
        assays = db.query(AssayResult).filter(AssayResult.run_id == run.id).all()
        assert assays
        for assay in assays:
            acquisition = db.get_one(Acquisition, assay.acquisition_id)
            segment = db.get_one(AcquisitionSourceSegment, assay.acquisition_source_segment_id)
            assert (assay.data_source_id, assay.measurement_id) == (source.id, None)
            assert acquisition.source_kind == "assay"
            assert (segment.data_source_id, segment.channel_kind) == (source.id, "assay_results")
            assert assay.observation_origin["kind"] == "assay_result"
        online = {
            code
            for (code,) in db.query(MeasurementType.code)
            .join(Measurement, Measurement.measurement_type_id == MeasurementType.id)
            .filter(Measurement.run_id == run.id)
        }
        offline = {
            code
            for (code,) in db.query(MeasurementType.code)
            .join(AssayResult, AssayResult.measurement_type_id == MeasurementType.id)
            .filter(AssayResult.run_id == run.id)
        }
        assert {"product_concentration", "dry_cell_weight", "glucose"} <= offline
        assert "temperature" in online
        assert online.isdisjoint(offline)
        samples = db.query(Sample).filter(Sample.run_id == run.id).all()
        assert {assay.sample_id for assay in assays} == {sample.id for sample in samples}
        job = db.query(IngestionJob).filter_by(data_source_id=source.id).one()
        audited = [
            (row.target_type, row.target_id, row.after_json)
            for row in db.query(AuditLog).filter(
                AuditLog.workspace_id == workspace.id,
                AuditLog.target_type.in_(["sample", "assay_result"])
                | (AuditLog.action == "ingest"),
            )
        ]
        assert audited == [
            (
                "ingestion_job",
                str(job.id),
                {
                    "data_source_id": str(source.id),
                    "run_id": str(run.id),
                    "samples_created": len(samples),
                    "assay_results_created": len(assays),
                },
            )
        ]

        again = load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test")

        assert (again.skipped, again.failed) == (1, 0), again.errors
        assert db.query(AssayResult).count() == len(assays)
        assert _source_kinds(db) == ["assay", "timeseries"]
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_an_assay_column_whose_unit_reaches_the_cut_loads_no_assay(guarded_database, tmp_path):
    engine = create_engine(guarded_database.database_url)
    db = sessionmaker(bind=engine)()
    try:
        workspace = _seed_workspace(db, "assay-cut-unit")
        renamed = {"Acetate (g/L)": f"Acetate (g/L{' ' * 47}x)"}
        manifest_path = _one_entry_manifest(tmp_path / "corpus", renamed=renamed)

        result = load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test")

        assert result.created == 1, result.errors
        loaded = {
            code
            for (code,) in db.query(MeasurementType.code).join(
                AssayResult, AssayResult.measurement_type_id == MeasurementType.id
            )
        }
        assert loaded and "acetate_conc" not in loaded
        assert db.query(MeasurementRaw).filter_by(column_name=renamed["Acetate (g/L)"]).count() > 0
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("site", "timezone"),
    [
        ("Redwood City PD", "America/Los_Angeles"),
        ("Durham GMP", "America/New_York"),
        ("Basel Pilot", "Europe/Zurich"),
        ("Singapore MSAT", "Asia/Singapore"),
        ("Cork Supply", "Europe/Dublin"),
        (None, "UTC"),
    ],
)
def test_corpus_runs_and_sources_use_the_site_timezone(guarded_database, tmp_path, site, timezone):
    engine = create_engine(guarded_database.database_url)
    try:
        with sessionmaker(bind=engine)() as db:
            workspace = _seed_workspace(db, "site-timezone")
            manifest_path = _one_entry_manifest(tmp_path / "corpus", changes={"site": site})

            result = load_corpus(
                db, manifest_path, workspace=workspace, actor="acceptance-test", timezone_name="UTC"
            )

            assert result.created == 1, result.errors
            assert db.query(Run).one().timezone == timezone
            assert {zone for (zone,) in db.query(DataSource.interpretation_timezone)} == {timezone}
    finally:
        engine.dispose()


@pytest.mark.integration
def test_run_loaded_before_assay_uploads_is_adopted_with_a_warning(guarded_database, tmp_path):
    engine = create_engine(guarded_database.database_url)
    db = sessionmaker(bind=engine)()
    try:
        workspace = _seed_workspace(db, "assays-before-upload")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        assert load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test").created
        db.query(AssayResult).delete()
        db.query(DataSource).filter_by(source_kind="assay").delete()
        db.commit()

        again = load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test")

        assert (again.skipped, again.failed) == (1, 0), again.errors
        assert len(again.warnings) == 1 and "replace the corpus" in again.warnings[0]
        assert _source_kinds(db) == ["timeseries"]
        assert db.query(AssayResult).count() == 0
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_resuming_a_loaded_run_keeps_its_assays_after_the_catalogue_changes(
    guarded_database, tmp_path
):
    engine = create_engine(guarded_database.database_url)
    db = sessionmaker(bind=engine)()
    try:
        workspace = _seed_workspace(db, "assays-catalogue-change")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        assert load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test").created
        db.query(MeasurementType).filter_by(code="acetate_conc").update({"code": "acetate_g_l"})
        db.commit()

        again = load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test")

        assert (again.skipped, again.failed, again.warnings) == (1, 0, []), again.errors
        assert _source_kinds(db) == ["assay", "timeseries"]
    finally:
        db.close()
        engine.dispose()


@pytest.mark.integration
def test_resuming_a_loaded_run_restores_its_retained_assay_file(guarded_database, tmp_path):
    engine = create_engine(guarded_database.database_url)
    db = sessionmaker(bind=engine)()
    try:
        workspace = _seed_workspace(db, "assays-restored")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")
        assert load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test").created
        source = db.query(DataSource).filter_by(source_kind="assay").one()
        retained = resolve_upload_path(db.get_one(UploadedFile, source.uploaded_file_id).file_path)
        retained.write_bytes(b"damaged")

        again = load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test")

        assert (again.skipped, again.failed) == (1, 0), again.errors
        assert hashlib.sha256(retained.read_bytes()).hexdigest() == source.checksum
    finally:
        db.close()
        engine.dispose()
