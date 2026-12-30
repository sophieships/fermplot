"""Retained observations are the source cells of a run's channel rows."""

from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.domain import MeasurementChannel, Unit
from app.services.retained_storage import RetainedStorageError
from tests.retained_execution_fixtures import (
    prepare,
    shifted_column,
)
from tests.retained_execution_fixtures import (
    scalar_fixture as scalar_fixture,
)
from tests.retained_replay import _chunk_records

pytestmark = pytest.mark.integration


def _records(fixture, prepared=None, kind="observations"):
    if prepared is None:
        prepared, _guard = prepare(fixture)
    return [
        record
        for chunk in prepared.chunks
        if chunk.kind == kind
        for record in _chunk_records(fixture.root, chunk, lambda: None)
    ]


def _cells(engine, run_id):
    with Session(engine) as db:
        return [
            (channel.ingestion_job_id, channel.data_source_id, channel.column_name, row)
            for channel in db.scalars(
                select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
            )
            for row in channel.row_index
        ]


def test_retained_records_name_the_source_cells_values_and_mappings_of_the_channel_rows(
    scalar_fixture,
):
    prepared, _guard = prepare(scalar_fixture)
    records = _records(scalar_fixture, prepared)
    with Session(scalar_fixture.engine) as db:
        channels = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == scalar_fixture.run_id)
        ).all()

    assert [
        (
            record.ingestion_job_id,
            record.origin.data_source_id,
            record.origin.column_name,
            record.origin.row_index,
        )
        for record in records
    ] == sorted(_cells(scalar_fixture.engine, scalar_fixture.run_id), key=lambda cell: cell[3])
    assert all(record.assay_result_id is None for record in records)
    assert all(record.data_source_id == record.origin.data_source_id for record in records)

    # The rows store no separate source value, so the reported value is the stored one.
    assert channels and all(channel.source_value is None for channel in channels)
    in_time = sorted(records, key=lambda record: record.native_time_hours.decode())
    assert [record.reported_value.decode() for record in in_time[:3]] == [1, 3, 8]
    assert [record.normalized_value.decode() for record in in_time[:3]] == [1, 3, 8]
    assert in_time[3].reported_value.kind == in_time[3].normalized_value.kind == "null"
    assert in_time[3].canonical_value.kind == "nan"

    assert {
        (record.category, record.identity, record.facts["id"])
        for record in _records(scalar_fixture, prepared, "provenance")
        if record.category != "source"
    } == {
        (category, identity, str(identity))
        for channel in channels
        for category, identity in (
            ("acquisition", channel.acquisition_id),
            ("normalization_mapping", channel.metric_mapping_id),
        )
        if identity is not None
    }


def test_a_reading_in_another_unit_reports_the_source_value(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        source_unit = db.scalar(select(Unit.id).where(Unit.symbol == "mg/L"))
        channel = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == fixture.run_id)
        ).one()
        row_at_one = channel.row_index[channel.time_hours.index(1.0)]
        shifted_column(db, channel, row_at_one, source_unit, original_value=3000.0)
        db.commit()

    shifted = next(
        record for record in _records(fixture) if record.origin.column_name == "shifted_source_unit"
    )

    assert shifted.source_unit_id == source_unit
    assert shifted.reported_value.decode() == 3000.0
    assert shifted.normalized_value.decode() == shifted.canonical_value.decode() == 3


@pytest.mark.parametrize("missing", ["source_value", "metric_mapping_id"])
def test_a_channel_row_from_before_its_writer_refuses_the_snapshot(scalar_fixture, missing):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        other_unit = db.scalar(select(Unit.id).where(Unit.symbol == "mg/L"))
        written = (
            {"source_unit_id": other_unit, "source_value": None}
            if missing == "source_value"
            else {"metric_mapping_id": None, "unit_evidence": {"mapping_id": str(uuid4())}}
        )
        db.execute(
            update(MeasurementChannel)
            .where(MeasurementChannel.run_id == fixture.run_id)
            .values(**written)
        )
        db.commit()

    with pytest.raises(RetainedStorageError, match="retained_channel_predates_writer"):
        prepare(fixture)


def test_points_of_a_source_whose_file_is_gone_are_retained_as_unavailable(scalar_fixture):
    admitted = {
        record.origin.row_index for record in _records(scalar_fixture) if record.exclusion is None
    }
    scalar_fixture.source_path.unlink()

    records = _records(scalar_fixture)

    assert admitted
    assert all(record.exclusion is not None for record in records)
    assert {
        record.origin.row_index
        for record in records
        if record.exclusion == "retained_source_unavailable"
    } == admitted
