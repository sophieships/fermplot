"""Points seeded through the scientific read fixture are the same in channel rows and row tables."""

import math
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CHANNEL_VALUE_CONDITION_CODES,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    Run,
    ValueCondition,
)
from app.services.scientific_eligibility import REVIEW_KEY
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_read_fixtures import curated_measurement, establish_scientific_read_fixture

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
READINGS = [(0.5, 2.0, "good"), (1.5, float("nan"), "bad"), (2.5, 4.0, "suspect")]


def _number(value):
    return None if value is None or math.isnan(value) else value


def _channel_points(db, run_id):
    points = {}
    for channel in db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
    ):
        qualities = channel.quality or [0] * channel.point_count
        conditions = channel.value_condition or [0] * channel.point_count
        for position, row in enumerate(channel.row_index):
            points[(channel.acquisition_source_segment_id, row)] = (
                _number(channel.value[position]),
                channel.time_hours[position],
                CHANNEL_QUALITY_CODES[qualities[position]],
                CHANNEL_VALUE_CONDITION_CODES[conditions[position]],
            )
    return points


def _row_table_points(db, run_id):
    points = {}
    for curated, normalized, raw in db.execute(
        select(Measurement, MeasurementNormalized, MeasurementRaw)
        .join(
            MeasurementNormalized, MeasurementNormalized.id == Measurement.normalized_measurement_id
        )
        .join(MeasurementRaw, MeasurementRaw.id == MeasurementNormalized.raw_measurement_id)
        .where(Measurement.run_id == run_id)
    ):
        row = curated.observation_origin["row_index"]
        assert raw.row_index == row
        assert normalized.acquisition_source_segment_id == curated.acquisition_source_segment_id
        assert (_number(normalized.value_numeric), normalized.time_hours) == (
            _number(curated.value_numeric),
            curated.time_hours,
        )
        assert normalized.value_condition == curated.value_condition
        assert normalized.quality == curated.quality
        points[(curated.acquisition_source_segment_id, row)] = (
            _number(curated.value_numeric),
            curated.time_hours,
            curated.quality,
            ValueCondition(curated.value_condition),
        )
    return points


def _reviewed_rows(db, run_id):
    reviewed = set()
    for channel in db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
    ):
        for group in (channel.unit_review or {}).get("groups", []):
            for first, last in group["rows"]:
                reviewed |= {
                    (channel.acquisition_source_segment_id, row)
                    for row in channel.row_index
                    if first <= row <= last
                }
    return reviewed


def _seed(db, run, metric, *, hours_offset=0.0, changes=None, **options):
    for position, (time_hours, value, quality) in enumerate(READINGS):
        point = curated_measurement(
            run,
            metric,
            time_hours=time_hours + hours_offset,
            value=value,
            quality=quality,
            ts_utc=START + timedelta(hours=time_hours + hours_offset),
        )
        for name, changed in (changes or {}).get(position, {}).items():
            setattr(point, name, changed)
        db.add(point)
    db.flush()
    establish_scientific_read_fixture(db, run_ids=[run.id], **options)
    db.flush()
    db.expire_all()


@pytest.mark.integration
@pytest.mark.parametrize(
    "options",
    [{}, {"new_acquisition": True}, {"coordinate_frame": "source_relative"}],
    ids=["appended", "new_acquisition", "source_relative"],
)
def test_seeded_points_are_the_same_in_channel_rows_and_row_tables(scalar_fixture, options):
    with Session(scalar_fixture.engine) as db:
        run = db.get_one(Run, scalar_fixture.run_id)
        glucose = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        other = db.scalar(
            select(MeasurementType)
            .where(MeasurementType.id != glucose.id)
            .order_by(MeasurementType.code)
        )
        other.default_unit_id = glucose.default_unit_id
        _seed(db, run, glucose, hours_offset=10.0, **options)
        _seed(db, run, other, **options)

        channel = _channel_points(db, run.id)
        rows = _row_table_points(db, run.id)
        assert len(rows) == 4 + 2 * len(READINGS)
        assert channel == rows
        assert _reviewed_rows(db, run.id) == set(rows)


@pytest.mark.integration
def test_an_authored_review_lands_in_unit_review_for_exactly_the_points_that_carry_it(
    scalar_fixture,
):
    with Session(scalar_fixture.engine) as db:
        run = db.get_one(Run, scalar_fixture.run_id)
        glucose = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        for point in db.scalars(select(Measurement).where(Measurement.run_id == run.id)):
            point.measurement_metadata = {
                key: value
                for key, value in (point.measurement_metadata or {}).items()
                if key != REVIEW_KEY
            }
        db.flush()
        _seed(db, run, glucose, hours_offset=10.0)

        carrying = {
            (point.acquisition_source_segment_id, point.observation_origin["row_index"])
            for point in db.scalars(select(Measurement).where(Measurement.run_id == run.id))
            if REVIEW_KEY in (point.measurement_metadata or {})
        }
        assert len(carrying) == len(READINGS)
        assert _reviewed_rows(db, run.id) == carrying
        assert len(_channel_points(db, run.id)) == 4 + len(READINGS)


@pytest.mark.integration
def test_points_of_one_metric_in_two_units_are_two_channels(scalar_fixture):
    with Session(scalar_fixture.engine) as db:
        run = db.get_one(Run, scalar_fixture.run_id)
        glucose = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        _seed(db, run, glucose, hours_offset=10.0, changes={1: {"unit_id": None}})

        rows = _row_table_points(db, run.id)
        assert _channel_points(db, run.id) == rows
        assert _reviewed_rows(db, run.id) == set(rows)
        units = db.scalars(
            select(MeasurementChannel.unit_id).where(MeasurementChannel.run_id == run.id)
        ).all()
        assert len(units) == 2
        assert len(set(units)) == 2


@pytest.mark.integration
def test_a_column_holding_two_metric_versions_has_no_channel_rows(scalar_fixture):
    with Session(scalar_fixture.engine) as db:
        run = db.get_one(Run, scalar_fixture.run_id)
        glucose = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        before = _channel_points(db, run.id)
        _seed(
            db,
            run,
            glucose,
            hours_offset=10.0,
            changes={1: {"measurement_type_version": glucose.current_version + 1}},
            new_acquisition=True,
        )

        assert len(_row_table_points(db, run.id)) == 4 + len(READINGS)
        assert _channel_points(db, run.id) == before
