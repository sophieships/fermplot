"""The database holds channel rows to their arrays, their workspace and their generation."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    Workspace,
)
from tests.upload_fixtures import ingested_channel_source, measurement_channel

pytestmark = pytest.mark.integration


@pytest.fixture
def channels(guarded_database):
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        workspaces = [
            Workspace(id=uuid4(), slug=f"channels-{uuid4().hex[:8]}", name=f"Channels {name}")
            for name in ("A", "B")
        ]
        metric = MeasurementType(id=uuid4(), code=f"channel-{uuid4().hex[:8]}", name="Channel")
        db.add_all([*workspaces, metric])
        db.flush()
        home, foreign = (ingested_channel_source(db, workspace.id) for workspace in workspaces)
        db.commit()
        yield db, home, foreign, metric.id
    engine.dispose()


def _refused(db, row) -> str:
    db.add(row)
    with pytest.raises(IntegrityError) as refused:
        db.flush()
    db.rollback()
    return refused.value.orig.sqlstate


def _stored(db, model, **filters) -> int:
    return db.scalar(select(func.count()).select_from(model).filter_by(**filters))


@pytest.mark.parametrize(
    "changes",
    [
        {"value": [0.1, 0.2]},
        {"row_index": [0, 1, 2, 3]},
        {"quality": [0, 1]},
        {"value_condition": [0, 0, 4, 0]},
    ],
)
def test_an_array_that_disagrees_with_point_count_is_refused(channels, changes):
    db, home, _, metric = channels
    assert _refused(db, measurement_channel(home, metric, **changes)) == "23514"


def test_a_channel_whose_run_belongs_to_another_workspace_is_refused(channels):
    db, home, foreign, metric = channels
    row = measurement_channel(home, metric, run_id=foreign.run.id)
    assert _refused(db, row) == "23503"


def test_a_second_row_for_the_same_generation_segment_and_chunk_is_refused(channels):
    db, home, _, metric = channels
    db.add(measurement_channel(home, metric))
    db.commit()
    assert _refused(db, measurement_channel(home, metric)) == "23505"
    db.add(measurement_channel(home, metric, chunk_no=1))
    db.commit()


def test_deleting_the_data_source_removes_its_channels_and_overrides(channels):
    db, home, foreign, metric = channels
    db.add_all([measurement_channel(home, metric), measurement_channel(foreign, metric)])
    db.add(MeasurementPointOverride(
        workspace_id=home.run.workspace_id, data_source_id=home.source.id,
        column_name="OD 600", row_index=1, excluded=True,
    ))
    db.commit()
    db.execute(delete(DataSource).where(DataSource.id == home.source.id))
    db.commit()
    assert _stored(db, MeasurementChannel, data_source_id=home.source.id) == 0
    assert _stored(db, MeasurementPointOverride, data_source_id=home.source.id) == 0
    assert _stored(db, MeasurementChannel, data_source_id=foreign.source.id) == 1


def test_deleting_the_ingestion_job_removes_its_channels(channels):
    db, home, _, metric = channels
    db.add(measurement_channel(home, metric))
    db.commit()
    db.execute(delete(IngestionJob).where(IngestionJob.id == home.job.id))
    db.commit()
    assert _stored(db, MeasurementChannel, ingestion_job_id=home.job.id) == 0
