"""Elapsed-time arithmetic and its PostgreSQL twins."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from sqlalchemy import Float, create_engine, literal, select, text
from sqlalchemy.dialects.postgresql import TIMESTAMP

from app.core.elapsed import (
    elapsed_hours,
    elapsed_origin,
    parse_day_bound,
    project_instant,
    validate_hour_window,
)
from app.db.elapsed import elapsed_hours_sql
from app.kernel.refusals import Refusal

ORIGIN = datetime(2024, 1, 1, tzinfo=UTC)
ONE_MICROSECOND_IN_HOURS = 1 / 3_600_000_000

# hypothesis takes naive bounds and applies the timezones to the drawn values.
_origins = st.datetimes(
    min_value=datetime(2000, 1, 1),  # noqa: DTZ001
    max_value=datetime(2090, 1, 1),  # noqa: DTZ001
    timezones=st.just(UTC),
)
_hours = st.floats(min_value=-20_000, max_value=20_000, allow_nan=False, allow_infinity=False)
_offsets = st.integers(min_value=-(10**12), max_value=10**12)


def test_elapsed_hours_counts_fractional_hours_either_side_of_the_origin():
    assert elapsed_hours(ORIGIN + timedelta(hours=36, minutes=30), ORIGIN) == 36.5
    assert elapsed_hours(ORIGIN - timedelta(minutes=45), ORIGIN) == -0.75


def test_project_instant_rounds_a_half_microsecond_the_way_postgresql_does():
    # timedelta(hours=h) lands one microsecond later, at .383501.
    assert project_instant(-497.65517124958336, ORIGIN) == datetime(
        2023, 12, 11, 6, 20, 41, 383502, tzinfo=UTC
    )


def test_project_instant_returns_utc_for_an_origin_in_another_zone():
    origin = datetime(2024, 1, 1, 2, tzinfo=timezone(timedelta(hours=2)))

    projected = project_instant(1.5, origin)

    assert projected == datetime(2024, 1, 1, 1, 30, tzinfo=UTC)
    assert projected.utcoffset() == timedelta(0)


def test_a_declared_origin_wins_over_an_earlier_instant():
    assert elapsed_origin(ORIGIN, [ORIGIN - timedelta(hours=2)], declared=True) == ORIGIN


def test_an_inferred_origin_moves_back_to_the_earliest_instant():
    earlier = ORIGIN - timedelta(hours=2)

    assert elapsed_origin(ORIGIN, [ORIGIN + timedelta(hours=1), earlier], declared=False) == earlier


def test_an_inferred_origin_stays_when_every_instant_is_later():
    later = [ORIGIN + timedelta(hours=1), ORIGIN + timedelta(hours=3)]

    assert elapsed_origin(ORIGIN, later, declared=False) == ORIGIN


def test_without_a_base_the_earliest_instant_is_the_origin():
    instants = [ORIGIN + timedelta(hours=3), ORIGIN + timedelta(hours=1)]

    assert elapsed_origin(None, instants, declared=False) == ORIGIN + timedelta(hours=1)
    assert elapsed_origin(None, [], declared=False) is None


def test_a_date_only_upper_bound_covers_the_whole_day_in_utc():
    assert parse_day_bound("2024-07-01", "started_before", end_of_day=True) == datetime(
        2024, 7, 2, tzinfo=UTC
    )
    assert parse_day_bound("2024-07-01", "started_after") == datetime(2024, 7, 1, tzinfo=UTC)


def test_a_day_bound_with_a_time_keeps_its_instant():
    assert parse_day_bound("2024-07-01T09:30:00Z", "started_before", end_of_day=True) == datetime(
        2024, 7, 1, 9, 30, tzinfo=UTC
    )
    assert parse_day_bound("2024-07-01T09:30:00+02:00", "started_after") == datetime(
        2024, 7, 1, 7, 30, tzinfo=UTC
    )
    assert parse_day_bound(None, "started_after") is None


def test_an_unparseable_day_bound_is_refused_with_its_field_name():
    with pytest.raises(Refusal) as refused:
        parse_day_bound("last tuesday", "started_after")

    assert refused.value.status == 422
    assert refused.value.detail == {
        "code": "invalid_run_filter",
        "message": "started_after must be an ISO 8601 date or datetime",
    }


@pytest.mark.parametrize(
    ("start", "end", "detail"),
    [
        (float("nan"), None, "start_hours must be finite"),
        (None, float("inf"), "end_hours must be finite"),
        (5.0, 4.0, "start_hours must be less than or equal to end_hours"),
    ],
)
def test_an_hour_window_is_refused(start, end, detail):
    with pytest.raises(Refusal) as refused:
        validate_hour_window(start, end)

    assert refused.value.status == 422
    assert refused.value.detail == {"code": "invalid_hour_window", "message": detail}


def test_an_hour_window_may_be_open_or_a_single_instant():
    validate_hour_window(None, None)
    validate_hour_window(-1.0, None)
    validate_hour_window(4.0, 4.0)


@pytest.fixture
def postgres(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with engine.connect() as connection:
            yield connection
    finally:
        engine.dispose()


_property_settings = settings(
    max_examples=200,
    deadline=None,
    derandomize=True,
    suppress_health_check=(HealthCheck.function_scoped_fixture,),
)


@pytest.mark.integration
@given(hours=_hours, origin=_origins)
@example(hours=-497.65517124958336, origin=ORIGIN)
@example(hours=1 / 7, origin=datetime(2024, 3, 9, 23, 59, 59, 999999, tzinfo=UTC))
@_property_settings
def test_project_instant_matches_postgresql_to_the_microsecond(postgres, hours, origin):
    in_postgres = postgres.scalar(
        select(
            literal(origin, TIMESTAMP(timezone=True))
            + literal(hours, Float) * text("INTERVAL '1 hour'")
        )
    )

    assert project_instant(hours, origin) == in_postgres


@pytest.mark.integration
@given(origin=_origins, offset_us=_offsets)
@example(origin=ORIGIN, offset_us=-1_791_558_616_498)
@example(origin=ORIGIN, offset_us=1)
@_property_settings
def test_elapsed_hours_matches_postgresql_to_the_microsecond(postgres, origin, offset_us):
    instant = origin + timedelta(microseconds=offset_us)
    in_postgres = postgres.scalar(
        select(elapsed_hours_sql(literal(instant, TIMESTAMP(timezone=True)), origin))
    )

    assert abs(elapsed_hours(instant, origin) - float(in_postgres)) < ONE_MICROSECOND_IN_HOURS
