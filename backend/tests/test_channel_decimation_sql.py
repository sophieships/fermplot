"""PostgreSQL coverage: numpy decimation returns the points the SQL selector returns."""

from __future__ import annotations

import math
import random
import statistics
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.db.bulk import insert_models_in_batches
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Measurement, MeasurementType, Run
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.channel_decimation import DecimatedSeries, decimate_series
from app.services.retained_measurements import (
    ORIGIN_COLUMNS,
    measurement_series_statement,
    select_retained_measurements,
)
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.scientific_read_fixtures import establish_scientific_read_fixture

_GENERATED_SERIES_COUNT = 40
_Rows = list[tuple[float, float | None, str | None]]


def _hourly(values: list[float | None]) -> _Rows:
    return [
        (float(hour), value, "blank" if value is None else None)
        for hour, value in enumerate(values)
    ]


_NAMED_SERIES: dict[str, tuple[_Rows, int]] = {
    # Intervals 0.68 and 5.19: PostgreSQL's interpolated median is one bit above their mean.
    "interpolated_median": ([(0.0, 1.0, None), (0.68, 2.0, None), (5.87, 3.0, None)], 10),
    # Constant, so bucketing these ten points would keep six of them.
    "count_at_budget": (_hourly([4.0] * 10), 10),
    # Interior buckets [2, 2], [1, 3], [3, 1] and [1, 3, 1]; odd_budget ties the maxima.
    "one_over_budget_with_ties": (
        _hourly([0.0, 2.0, 2.0, 1.0, 3.0, 3.0, 1.0, 1.0, 3.0, 1.0, 0.0]),
        10,
    ),
    "odd_budget": (_hourly([0.0, 2.0, 0.0, 2.0, 1.0, 2.0, 0.0] * 4 + [3.0, 1.0, 3.0]), 11),
    "ends_unavailable": (_hourly([float(hour % 5) for hour in range(14)] + [None, None]), 10),
    "no_positive_interval": ([(1.5, float(value % 4), None) for value in range(14)], 10),
}


def _actor() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="channel-decimation-test",
        principal_type="service",
        roles=["viewer"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID,
            slug="channel-decimation-test",
            name="Channel Decimation Test",
            role="viewer",
        ),
    )


def _generated_rows(rng: random.Random) -> _Rows:
    """Draw one series as (time, value, value condition) rows in time order."""
    length = rng.choice([0, 1, 2, 9, 10, 11, 40, 41, 120, 400])
    cadence = rng.choice(("regular", "jittered", "duplicates"))
    shape = rng.choice(("ties", "constant", "noise", "infinite"))
    unavailable_rate = rng.choice((0.0, 0.0, 0.05, 0.3))
    gap_rate = rng.choice((0.0, 0.02))
    rows: _Rows = []
    time_hours = rng.uniform(-5, 5)
    for index in range(length):
        if cadence == "regular":
            time_hours += 0.1
        elif cadence == "jittered":
            time_hours += rng.uniform(0.01, 1.0)
        elif index % 3:
            time_hours += 0.3
        if rng.random() < gap_rate:
            time_hours += rng.uniform(1, 30)
        if rng.random() < unavailable_rate:
            rows.append(
                (time_hours, *rng.choice(((math.nan, "nan"), (None, "blank"))))
            )
            continue
        if shape == "ties":
            value = float(rng.randint(-2, 2))
        elif shape == "constant":
            value = 7.25
        elif shape == "infinite" and rng.random() < 0.1:
            value = rng.choice((math.inf, -math.inf))
        else:
            value = rng.gauss(0, 100)
        rows.append((time_hours, value, None))
    return rows


def _stored_series(db: Session, run_id):
    """Read one run's whole eligible series through the selector's own relation and order."""
    domain = measurement_series_statement(
        [Measurement.run_id == run_id, Measurement.workspace_id == DEVELOPMENT_SANDBOX_ID],
        unit_fingerprints=unit_evidence_fingerprints(db),
    ).subquery()
    return db.execute(
        select(
            domain.c.measurement_id,
            domain.c.time_hours,
            domain.c.value_numeric,
            domain.c.unavailable,
        )
        .where(domain.c.ineligibility_reason.is_(None), domain.c.variable_name.isnot(None))
        .order_by(
            domain.c.time_hours,
            *(domain.c[name] for name in ORIGIN_COLUMNS),
            domain.c.measurement_id,
        )
    ).all()


@pytest.mark.integration
def test_decimation_returns_the_sql_selector_points_for_stored_series(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    rng = random.Random(2137)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            # Infinite values probe selector algebra outside the constrained storage domain.
            db.execute(
                text(
                    "ALTER TABLE measurements DROP CONSTRAINT "
                    "chk_measurements_value_numeric_not_infinite"
                )
            )
            metric = MeasurementType(
                id=uuid4(),
                code="channel_decimation_metric",
                name="Channel decimation metric",
                current_version=1,
            )
            db.add(metric)
            series: list[tuple[str | None, _Rows, int]] = [
                (name, rows, max_points) for name, (rows, max_points) in _NAMED_SERIES.items()
            ] + [
                (None, _generated_rows(rng), rng.choice((10, 11, 12, 40, 1000)))
                for _ in range(_GENERATED_SERIES_COUNT)
            ]
            runs: list[tuple[str | None, Run, int]] = []
            for index, (name, rows, max_points) in enumerate(series):
                run = Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name=f"Channel decimation {index}",
                    status="completed",
                )
                db.add(run)
                db.flush()
                if rows:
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
                                quality="good",
                                value_numeric=value,
                                value_text="missing" if value is None else None,
                                value_condition=condition,
                            )
                            for time_hours, value, condition in rows
                        ],
                    )
                runs.append((name, run, max_points))
            establish_scientific_read_fixture(db, run_ids=[run.id for _, run, _ in runs])
            db.commit()

            named: dict[str, DecimatedSeries] = {}
            interior_reasons: set[str | None] = set()
            terminal_reasons = 0
            decimated_count = 0
            interpolated_medians = 0
            for name, run, max_points in runs:
                stored = _stored_series(db, run.id)
                times = [row.time_hours for row in stored]
                decimated = decimate_series(
                    times,
                    [math.nan if row.value_numeric is None else row.value_numeric for row in stored],
                    max_points,
                    unavailable=[row.unavailable for row in stored],
                )
                retained = select_retained_measurements(
                    db, _actor(), run_ids=[run.id], max_points=max_points
                ).rows

                assert [stored[index].measurement_id for index in decimated.indices] == [
                    row.measurement_id for row in retained
                ]
                assert decimated.gap_after.tolist() == [row.gap_after for row in retained]
                assert decimated.gap_reasons == tuple(row.gap_reason for row in retained)
                if retained:
                    assert decimated.terminal_gap_reason == retained[-1].terminal_gap_reason
                    assert decimated.median_interval_hours == retained[0].median_interval_hours
                    assert decimated.original_point_count == retained[0].original_point_count
                else:
                    assert decimated.original_point_count == 0

                if name is not None:
                    named[name] = decimated
                interior_reasons.update(decimated.gap_reasons)
                terminal_reasons += decimated.terminal_gap_reason == "source_unavailable"
                decimated_count += decimated.original_point_count > max_points
                plottable_times = [
                    row.time_hours
                    for row in stored
                    if not row.unavailable and row.value_numeric is not None
                ]
                positive = [
                    later - earlier
                    for earlier, later in zip(plottable_times, plottable_times[1:], strict=False)
                    if later > earlier
                ]
                interpolated_medians += bool(positive) and (
                    statistics.median(positive) != decimated.median_interval_hours
                )

            assert {"cadence", "source_unavailable"} <= interior_reasons
            assert terminal_reasons >= 2
            assert decimated_count >= 9
            assert interpolated_medians >= 1

            assert named["count_at_budget"].indices.size == 10
            assert named["one_over_budget_with_ties"].original_point_count == 11
            assert named["one_over_budget_with_ties"].indices.tolist() == [
                *(0, 1, 3, 4, 5, 6, 7, 8, 10)
            ]
            assert named["odd_budget"].original_point_count == 31
            assert named["odd_budget"].indices.size == 10
            assert named["ends_unavailable"].original_point_count == 14
            assert named["ends_unavailable"].terminal_gap_reason == "source_unavailable"
            assert "source_unavailable" not in named["ends_unavailable"].gap_reasons
            assert named["no_positive_interval"].original_point_count == 14
            assert named["no_positive_interval"].median_interval_hours is None
            assert not named["no_positive_interval"].gap_after.any()
    finally:
        engine.dispose()
