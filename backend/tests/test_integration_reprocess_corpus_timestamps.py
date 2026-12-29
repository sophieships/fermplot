"""Reprocessing a corpus data source must reproduce its whole time frame (#546, #633).

A corpus source parses as a relative frame and gets its absolute instants from the
declared origin the manifest supplies, so a rerun that reads the persisted origin
has to land on the same channel time frame and run boundaries.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.corpus.loader import load_corpus
from app.models.domain import DataSource, MeasurementChannel, Run
from app.services.ingestion_pipeline import IngestionPipeline
from tests.corpus_loader_fixtures import _one_entry_manifest, _seed_workspace


def _session():
    engine = create_engine(os.environ["DATABASE_URL"])
    return sessionmaker(bind=engine)()


def _channels(db, source_id, run_id) -> list[tuple]:
    """Channel time coordinates ordered for exact comparison across reprocess."""
    return sorted(
        (
            ch.column_name,
            ch.measurement_type_id,
            ch.time_source,
            ch.ts_utc,
            tuple(ch.time_hours),
        )
        for ch in db.query(MeasurementChannel).filter(
            MeasurementChannel.data_source_id == source_id,
            MeasurementChannel.run_id == run_id,
        )
    )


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
        before = _channels(db, source.id, run.id)
        boundaries = (run.origin_ts_utc, run.run_start_ts_utc, run.run_end_ts_utc)
        assert before
        assert all(
            time_source == "projected" and ts_utc is None and len(time_hours) > 0
            for _, _, time_source, ts_utc, time_hours in before
        )
        assert all(boundary is not None for boundary in boundaries)

        IngestionPipeline(db).reprocess(
            data_source_id=str(source.id),
            actor="reprocess-test",
            workspace_id=workspace.id,
        )
        db.commit()

        db.expire_all()
        run = db.query(Run).one()
        assert _channels(db, source.id, run.id) == before
        assert (run.origin_ts_utc, run.run_start_ts_utc, run.run_end_ts_utc) == boundaries
    finally:
        db.close()
