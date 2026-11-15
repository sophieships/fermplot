"""A corpus run's assays are an assay upload of their own, on assay acquisitions."""

from collections import Counter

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
    Measurement,
    Run,
    Sample,
)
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
            acquisition = db.get(Acquisition, assay.acquisition_id)
            segment = db.get(AcquisitionSourceSegment, assay.acquisition_source_segment_id)
            assert (assay.data_source_id, assay.measurement_id) == (source.id, None)
            assert acquisition.source_kind == "assay"
            assert (segment.data_source_id, segment.channel_kind) == (source.id, "assay_results")
            assert assay.observation_origin["kind"] == "assay_result"
            curated = (
                db.query(Measurement)
                .filter(
                    Measurement.run_id == run.id,
                    Measurement.measurement_type_id == assay.measurement_type_id,
                    Measurement.time_hours == db.get(Sample, assay.sample_id).sample_time_hours,
                )
                .one()
            )
            assert curated.value_numeric == pytest.approx(assay.value_numeric)
        samples = db.query(Sample).filter(Sample.run_id == run.id).all()
        assert {assay.sample_id for assay in assays} == {sample.id for sample in samples}
        audited = Counter(
            target_type
            for (target_type,) in db.query(AuditLog.target_type).filter(
                AuditLog.workspace_id == workspace.id,
                AuditLog.target_type.in_(["sample", "assay_result"]),
            )
        )
        assert audited == {"sample": len(samples), "assay_result": len(assays)}

        again = load_corpus(db, manifest_path, workspace=workspace, actor="acceptance-test")

        assert (again.skipped, again.failed) == (1, 0), again.errors
        assert db.query(AssayResult).count() == len(assays)
        assert _source_kinds(db) == ["assay", "timeseries"]
    finally:
        db.close()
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
