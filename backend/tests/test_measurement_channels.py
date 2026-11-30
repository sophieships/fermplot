"""The database holds channel rows to their arrays, their workspace and their generation."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    CurationAction,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    MetricMapping,
    Unit,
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


def test_deleting_the_data_source_removes_its_channels(channels):
    db, home, foreign, metric = channels
    db.add_all([measurement_channel(home, metric), measurement_channel(foreign, metric)])
    db.commit()
    db.execute(delete(DataSource).where(DataSource.id == home.source.id))
    db.commit()
    assert _stored(db, MeasurementChannel, data_source_id=home.source.id) == 0
    assert _stored(db, MeasurementChannel, data_source_id=foreign.source.id) == 1


def test_deleting_the_ingestion_job_removes_its_channels(channels):
    db, home, _, metric = channels
    db.add(measurement_channel(home, metric))
    db.commit()
    db.execute(delete(IngestionJob).where(IngestionJob.id == home.job.id))
    db.commit()
    assert _stored(db, MeasurementChannel, ingestion_job_id=home.job.id) == 0


def _two_units(db) -> list:
    return list(db.scalars(select(Unit.id).order_by(Unit.id).limit(2)))


def _mapping(db, lineage, metric) -> MetricMapping:
    mapping = MetricMapping(
        id=uuid4(),
        data_source_id=lineage.source.id,
        column_name="OD 600",
        measurement_type_id=metric,
        resolution_method="manual",
    )
    db.add(mapping)
    db.commit()
    return mapping


def _refused_at_commit(db) -> str:
    with pytest.raises(IntegrityError) as refused:
        db.commit()
    db.rollback()
    return refused.value.orig.sqlstate


def test_source_values_are_held_only_where_the_source_unit_differs(channels):
    db, home, _, metric = channels
    canonical, source = _two_units(db)
    reported = [100.0, None, 400.0]
    same_unit = {"unit_id": canonical, "source_unit_id": canonical, "source_value": reported}
    assert _refused(db, measurement_channel(home, metric, **same_unit)) == "23514"
    unnamed = {"unit_id": canonical, "source_value": reported}
    assert _refused(db, measurement_channel(home, metric, **unnamed)) == "23514"
    converted = {"unit_id": canonical, "source_unit_id": source}
    short = {**converted, "source_value": [100.0, 200.0]}
    assert _refused(db, measurement_channel(home, metric, **short)) == "23514"
    row = measurement_channel(home, metric, **converted, source_value=reported)
    db.add(row)
    db.commit()
    assert db.scalar(select(MeasurementChannel.source_value).filter_by(id=row.id)) == reported


def test_a_channel_names_only_a_mapping_of_its_own_source(channels):
    db, home, foreign, metric = channels
    own, other = _mapping(db, home, metric), _mapping(db, foreign, metric)
    db.add(measurement_channel(home, metric, metric_mapping_id=other.id))
    assert _refused_at_commit(db) == "23503"
    row = measurement_channel(home, metric, metric_mapping_id=own.id)
    db.add(row)
    db.commit()
    db.execute(delete(MetricMapping).where(MetricMapping.id == own.id))
    assert _refused_at_commit(db) == "23503"
    db.execute(delete(MetricMapping).where(MetricMapping.id == own.id))
    db.execute(delete(MeasurementChannel).where(MeasurementChannel.id == row.id))
    db.commit()
    assert _stored(db, MetricMapping, id=own.id) == 0


def _action(db, lineage) -> CurationAction:
    action = CurationAction(
        id=uuid4(),
        workspace_id=lineage.run.workspace_id,
        action_type="mark_invalid",
        actor="curator",
    )
    db.add(action)
    db.commit()
    return action


def _override(lineage, action, **changes) -> MeasurementPointOverride:
    values = {
        "curation_action_id": action.id,
        "workspace_id": lineage.run.workspace_id,
        "data_source_id": lineage.source.id,
        "column_name": "OD 600",
        "row_index": 1,
        "quality": "bad",
    }
    return MeasurementPointOverride(**{**values, **changes})


def test_an_override_of_another_workspaces_source_is_refused(channels):
    db, home, foreign, _ = channels
    action = _action(db, home)
    row = _override(home, action, data_source_id=foreign.source.id)
    assert _refused(db, row) == "23503"


def test_an_override_by_another_workspaces_action_is_refused(channels):
    db, home, foreign, _ = channels
    assert _refused(db, _override(home, _action(db, foreign))) == "23503"


@pytest.mark.parametrize(
    "changes",
    [
        {"quality": None},
        {"quality": "questionable"},
        {"value": float("nan")},
        {"value": float("inf")},
        {"row_index": -1},
    ],
)
def test_an_override_that_sets_no_storable_field_is_refused(channels, changes):
    db, home, _, _ = channels
    assert _refused(db, _override(home, _action(db, home), **changes)) == "23514"


def test_two_actions_override_one_point_and_one_action_overrides_it_once(channels):
    db, home, _, _ = channels
    first, second = _action(db, home), _action(db, home)
    db.add_all([_override(home, first), _override(home, second, quality=None, value=0.3)])
    db.commit()
    assert _refused(db, _override(home, first, quality="suspect")) == "23505"
    assert _stored(db, MeasurementPointOverride, data_source_id=home.source.id) == 2


def test_deleting_the_curation_action_removes_its_overrides(channels):
    db, home, _, _ = channels
    removed, kept = _action(db, home), _action(db, home)
    db.add_all([_override(home, removed), _override(home, removed, row_index=2)])
    db.add(_override(home, kept))
    db.commit()
    db.execute(delete(CurationAction).where(CurationAction.id == removed.id))
    db.commit()
    assert _stored(db, MeasurementPointOverride, curation_action_id=removed.id) == 0
    assert _stored(db, MeasurementPointOverride, curation_action_id=kept.id) == 1


def test_deleting_the_data_source_removes_its_overrides(channels):
    db, home, _, _ = channels
    db.add(_override(home, _action(db, home)))
    db.commit()
    db.execute(delete(DataSource).where(DataSource.id == home.source.id))
    db.commit()
    assert _stored(db, MeasurementPointOverride, data_source_id=home.source.id) == 0
