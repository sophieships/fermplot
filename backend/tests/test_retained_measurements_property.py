"""Property coverage for PostgreSQL retained-measurement selection.

Set ``FERMPLOT_RETAINED_PROPERTY_MAX_EXAMPLES`` to override the deterministic
200-example default for an explicit extended evidence run.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.quality import DEFAULT_QUALITY_FILTER
from app.db.bulk import insert_models_in_batches
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Measurement, MeasurementType, Run
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.channel_decimation import decimate_series
from app.services.channel_series import read_channel_series
from tests.downsample_reference import downsample_series, gap_after_flags
from tests.scientific_read_fixtures import establish_scientific_read_fixture

_DEFAULT_MAX_EXAMPLES = 200
_MAX_EXAMPLES = int(
    os.environ.get("FERMPLOT_RETAINED_PROPERTY_MAX_EXAMPLES", _DEFAULT_MAX_EXAMPLES)
)


class _MeasurementTime(float):
    """Timestamp carrying the source measurement ID through the Python oracle."""

    measurement_id: UUID

    def __new__(cls, value: float, measurement_id: UUID):
        instance = super().__new__(cls, value)
        instance.measurement_id = measurement_id
        return instance


@dataclass(frozen=True)
class _Series:
    times: tuple[float, ...]
    values: tuple[float, ...]


@dataclass(frozen=True)
class _PropertyDatabase:
    db: Session
    metric: MeasurementType


@st.composite
def _series(draw: st.DrawFn) -> _Series:
    long_series = draw(st.sampled_from([False] * 49 + [True]))
    length = draw(
        st.integers(min_value=201, max_value=5_000)
        if long_series
        else st.integers(min_value=0, max_value=200)
    )
    duplicate_width = draw(st.integers(min_value=1, max_value=5))
    time_offset = draw(st.integers(min_value=-10_000, max_value=10_000))
    base_times = [float(time_offset + index // duplicate_width) for index in range(length)]
    if length >= 2 and draw(st.booleans()):
        gap_index = draw(st.integers(min_value=1, max_value=length - 1))
        gap_width = draw(st.integers(min_value=5, max_value=100))
        times = tuple(
            time_hours + (gap_width if index >= gap_index else 0)
            for index, time_hours in enumerate(base_times)
        )
    else:
        times = tuple(base_times)

    mode = draw(st.sampled_from(("repeats", "increasing", "decreasing", "single_spike")))
    baseline = draw(st.integers(min_value=-1_000_000, max_value=1_000_000))
    if mode == "repeats":
        period = draw(st.integers(min_value=1, max_value=11))
        values = tuple(float(baseline + index % period) for index in range(length))
    elif mode == "increasing":
        step = draw(st.integers(min_value=0, max_value=100))
        values = tuple(float(baseline + index * step) for index in range(length))
    elif mode == "decreasing":
        step = draw(st.integers(min_value=0, max_value=100))
        values = tuple(float(baseline - index * step) for index in range(length))
    else:
        values_list = [float(baseline)] * length
        if length:
            spike_index = draw(st.integers(min_value=0, max_value=length - 1))
            spike_size = draw(st.integers(min_value=1, max_value=1_000_000))
            spike_sign = draw(st.sampled_from((-1, 1)))
            values_list[spike_index] = float(baseline + spike_sign * spike_size)
        values = tuple(values_list)
    return _Series(times=times, values=values)


def _actor() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="retained-property-test",
        principal_type="service",
        roles=["viewer"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID,
            slug="retained-property-test",
            name="Retained Property Test",
            role="viewer",
        ),
    )


@pytest.fixture
def retained_property_database(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
) -> _PropertyDatabase:
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(),
                code="retained_property_metric",
                name="Retained property metric",
                current_version=1,
            )
            db.add(metric)
            db.commit()
            yield _PropertyDatabase(db=db, metric=metric)
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.scale
@given(series=_series(), max_points=st.integers(min_value=10, max_value=2_000))
@settings(
    max_examples=_MAX_EXAMPLES,
    deadline=None,
    derandomize=True,
    suppress_health_check=(HealthCheck.function_scoped_fixture,),
)
def test_postgresql_selector_matches_python_oracle_for_generated_series(
    retained_property_database: _PropertyDatabase,
    series: _Series,
    max_points: int,
):
    db = retained_property_database.db
    metric = retained_property_database.metric
    run = Run(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name="Retained property run",
        status="completed",
    )
    db.add(run)
    db.flush()
    measurement_ids = tuple(uuid4() for _ in series.times)
    source_rows = sorted(
        zip(measurement_ids, series.times, series.values, strict=True),
        key=lambda row: (row[1], row[0]),
    )
    if source_rows:
        insert_models_in_batches(
            db,
            [
                Measurement(
                    id=measurement_id,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=time_hours,
                    quality="good",
                    value_numeric=value,
                )
                for measurement_id, time_hours, value in reversed(source_rows)
            ],
        )
    oracle_times = [
        _MeasurementTime(time_hours, measurement_id)
        for measurement_id, time_hours, _value in source_rows
    ]
    source_values = [value for _measurement_id, _time_hours, value in source_rows]
    retained_times, _retained_values, original_count = downsample_series(
        oracle_times,
        source_values,
        max_points,
    )
    expected_ids = [time.measurement_id for time in retained_times]

    establish_scientific_read_fixture(db, run_ids=[run.id])
    ids = {
        json.dumps(origin, sort_keys=True): measurement_id
        for origin, measurement_id in db.execute(
            select(Measurement.observation_origin, Measurement.id).where(
                Measurement.run_id == run.id
            )
        )
    }
    retained_ids: list[UUID] = []
    retained_gap_after: list[bool] = []
    retained_hours: list[float] = []
    retained_values: list[float] = []
    for stored in read_channel_series(db, _actor(), run_ids=[run.id]).series:
        points = stored.points
        decimated = decimate_series(
            points.time_hours, points.value, max_points, unavailable=points.unavailable
        )
        retained_ids = [
            ids[json.dumps(points.point(index).observation_origin, sort_keys=True)]
            for index in decimated.indices
        ]
        retained_gap_after = decimated.gap_after.tolist()
        retained_hours = points.time_hours[decimated.indices].tolist()
        retained_values = points.value[decimated.indices].tolist()
    input_ids = set(measurement_ids)

    index_by_id = {
        measurement_id: index
        for index, (measurement_id, _time_hours, _value) in enumerate(source_rows)
    }
    expected_gap_after = gap_after_flags(
        [time_hours for _measurement_id, time_hours, _value in source_rows],
        [index_by_id[measurement_id] for measurement_id in expected_ids],
    )

    assert retained_ids == expected_ids
    assert retained_gap_after == expected_gap_after
    assert original_count == len(source_rows)
    assert len(retained_ids) <= max_points
    assert retained_hours == sorted(retained_hours)
    assert set(retained_ids) <= input_ids
    if source_rows:
        assert retained_ids[0] == source_rows[0][0]
        assert retained_ids[-1] == source_rows[-1][0]
        assert min(source_values) in retained_values
        assert max(source_values) in retained_values


_BAD_PROPERTY_MAX_EXAMPLES = 25
# The endpoint's own ceiling for this property; `kept` is always longer.
_MAX_DEFAULT_POINTS = 40


def _seed_series(
    db: Session,
    metric: MeasurementType,
    rows: list[tuple[float, float, str]],
) -> Run:
    run = Run(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name="Quality property run",
        status="completed",
    )
    db.add(run)
    db.flush()
    insert_models_in_batches(
        db,
        [
            Measurement(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=run.id,
                measurement_type_id=metric.id,
                measurement_type_version=1,
                time_hours=time_hours,
                quality=quality,
                value_numeric=value,
            )
            for time_hours, value, quality in rows
        ],
    )
    establish_scientific_read_fixture(db, run_ids=[run.id])
    return run


_PUBLISHED_SERIES_FIELDS = (
    "times",
    "values",
    "qualities",
    "gap_after",
    "median_interval_hours",
    "original_point_count",
    "downsampled",
)


def _published_series(payload: dict) -> dict:
    variable = payload["variables"][0]
    return {field: variable[field] for field in _PUBLISHED_SERIES_FIELDS}


@pytest.fixture
def quality_property_client(
    retained_property_database: _PropertyDatabase,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    with TestClient(app) as client:
        yield client


@pytest.mark.integration
@given(
    kept=st.lists(
        st.tuples(
            st.floats(min_value=0, max_value=500, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
            st.sampled_from(("good", "suspect")),
        ),
        # Always more rows than the largest `max_points`, so every example is reduced.
        # The property is about bucket boundaries and pinned extrema, and a read that
        # returns every row never builds them.
        min_size=_MAX_DEFAULT_POINTS + 1,
        max_size=_MAX_DEFAULT_POINTS + 30,
        # Distinct times: source order is (time_hours, measurement_id), so a tie would be
        # broken by ids that necessarily differ between the two runs being compared.
        unique_by=lambda row: row[0],
    ),
    dropped=st.lists(
        st.tuples(
            st.floats(min_value=0, max_value=500, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-1e9, max_value=1e9, allow_nan=False, allow_infinity=False),
        ),
        min_size=1,
        max_size=20,
    ),
    max_points=st.integers(min_value=10, max_value=_MAX_DEFAULT_POINTS),
)
@settings(
    max_examples=_BAD_PROPERTY_MAX_EXAMPLES,
    deadline=None,
    derandomize=True,
    suppress_health_check=(HealthCheck.function_scoped_fixture,),
)
def test_bad_rows_cannot_change_a_default_quality_read(
    retained_property_database: _PropertyDatabase,
    quality_property_client: TestClient,
    kept: list[tuple[float, float, str]],
    dropped: list[tuple[float, float]],
    max_points: int,
):
    db = retained_property_database.db
    metric = retained_property_database.metric
    without_bad = _seed_series(db, metric, list(kept))
    with_bad = _seed_series(
        db,
        metric,
        list(kept) + [(time_hours, value, "bad") for time_hours, value in dropped],
    )
    db.commit()

    # Through the endpoint, with no `quality` parameter: naming the default here instead
    # would keep passing after the endpoint stopped applying one.
    params = {"series_representation": "acquisition-v1", "max_points": max_points}
    baseline = quality_property_client.get(
        f"/api/runs/{without_bad.id}/data?series_representation=acquisition-v1", params=params
    )
    contaminated = quality_property_client.get(
        f"/api/runs/{with_bad.id}/data?series_representation=acquisition-v1", params=params
    )

    assert baseline.status_code == 200, baseline.text
    assert contaminated.status_code == 200, contaminated.text
    baseline_body = baseline.json()
    assert baseline_body["quality_filter"] == list(DEFAULT_QUALITY_FILTER)
    baseline_series = _published_series(baseline_body)
    assert baseline_series["downsampled"] is True
    assert len(baseline_series["times"]) < len(kept)
    assert baseline_series["original_point_count"] == len(kept)

    assert _published_series(contaminated.json()) == baseline_series
