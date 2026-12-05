"""Reprocessing a corpus data source must reproduce its whole time frame (#546, #633).

A corpus source parses as a relative frame and gets its absolute instants from the
declared origin the manifest supplies, so a rerun that reads the persisted origin
has to land on exactly the same ``ts_utc`` and ``time_hours`` in all three layers.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.corpus.loader import load_corpus
from app.models.domain import DataSource, Measurement, MeasurementNormalized, MeasurementRaw, Run
from app.services.ingestion_pipeline import IngestionPipeline
from tests.corpus_loader_fixtures import _one_entry_manifest, _seed_workspace


def _session():
    engine = create_engine(os.environ["DATABASE_URL"])
    return sessionmaker(bind=engine)()


def _layers(db, source_id, run_id) -> dict[str, list[tuple]]:
    """Every layer's records with their time coordinates, ordered for comparison."""
    return {
        "raw": sorted(
            (row.time_hours, row.ts_utc, row.column_name)
            for row in db.query(MeasurementRaw).filter(MeasurementRaw.data_source_id == source_id)
        ),
        "normalized": sorted(
            (row.time_hours, row.ts_utc, row.measurement_type_id)
            for row in db.query(MeasurementNormalized).filter(
                MeasurementNormalized.data_source_id == source_id
            )
        ),
        "curated": sorted(
            (row.time_hours, row.ts_utc, row.measurement_type_id)
            for row in db.query(Measurement).filter(Measurement.run_id == run_id)
        ),
    }


@pytest.mark.integration
def test_reprocess_reproduces_a_corpus_run_time_frame(requires_postgres, tmp_path):
    db = _session()
    try:
        workspace = _seed_workspace(db, "reprocess-corpus-timestamps")
        manifest_path = _one_entry_manifest(tmp_path / "corpus")

        result = load_corpus(
            db,
            manifest_path,
            workspace=workspace,
            actor="reprocess-test",
        )
        assert result.created == 1, result.errors

        run = db.query(Run).one()
        source = db.query(DataSource).filter_by(source_kind="timeseries").one()
        assert source.origin_provenance == "relative_frame"
        assert run.origin_kind == "declared"
        before = _layers(db, source.id, run.id)
        boundaries = (run.origin_ts_utc, run.run_start_ts_utc, run.run_end_ts_utc)
        assert all(
            time_hours is not None and ts_utc is not None
            for rows in before.values()
            for time_hours, ts_utc, _ in rows
        )

        IngestionPipeline(db).reprocess(
            data_source_id=str(source.id),
            actor="reprocess-test",
            workspace_id=workspace.id,
        )
        db.commit()

        db.expire_all()
        run = db.query(Run).one()
        assert _layers(db, source.id, run.id) == before
        assert (run.origin_ts_utc, run.run_start_ts_utc, run.run_end_ts_utc) == boundaries
    finally:
        db.close()
