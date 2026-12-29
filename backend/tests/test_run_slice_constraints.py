"""Database constraints the run slice adds: the run lifecycle and channel value conditions."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import DataSource, IngestionJob, MeasurementChannel, MeasurementType
from app.services.acquisitions import ensure_source_segment
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest_session,
    prepare_catalog,
)

pytestmark = pytest.mark.integration


def test_the_database_refuses_a_status_outside_the_run_lifecycle(requires_postgres, monkeypatch):
    ingest_session()
    run_id = create_run("status check")
    with SessionLocal() as db, pytest.raises(IntegrityError):
        db.execute(text("UPDATE runs SET status = 'bogus' WHERE id = :id"), {"id": run_id})


@pytest.mark.parametrize(
    ("value", "condition"),
    [(float("nan"), None), (1.5, [0]), (float("inf"), None)],
    ids=["nan-without-condition", "all-finite-sparse-array", "infinite-value"],
)
def test_the_database_pairs_the_channel_condition_with_the_value(
    requires_postgres, monkeypatch, value, condition
):
    ingest_session()
    prepare_catalog()
    run_id = create_run("condition check")
    with SessionLocal() as db:
        metric_id = db.query(MeasurementType.id).order_by(MeasurementType.code).limit(1).scalar()
        source = DataSource(
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=run_id,
            source_type="csv_upload",
            source_name="condition.csv",
        )
        db.add(source)
        db.flush()
        job = IngestionJob(
            data_source_id=source.id,
            status="completed",
            completed_at=datetime.now(timezone.utc),
        )
        db.add(job)
        segment = ensure_source_segment(
            db,
            source,
            channel_key="col",
            channel_kind="parser_column",
            coordinate_frame="source_relative",
        )
        db.flush()
        row = MeasurementChannel(
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=run_id,
            data_source_id=source.id,
            ingestion_job_id=job.id,
            acquisition_id=segment.acquisition_id,
            acquisition_source_segment_id=segment.id,
            measurement_type_id=metric_id,
            measurement_type_version=1,
            column_name="col",
            unit_resolution="absent",
            time_source="export",
            point_count=1,
            first_time_hours=1.0,
            last_time_hours=1.0,
            row_index=[0],
            time_hours=[1.0],
            value=[value],
            value_condition=condition,
        )
        db.add(row)
        with pytest.raises(IntegrityError):
            db.flush()
