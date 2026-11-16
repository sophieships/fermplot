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
from app.services.channel_decimation import decimate_series
from app.services.retained_measurements import (
    ORIGIN_COLUMNS,
    measurement_series_statement,
    select_retained_measurements,
)
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.scientific_read_fixtures import establish_scientific_read_fixture

_SERIES_COUNT = 40
# Intervals 0.68 and 5.19: PostgreSQL's interpolated median is one bit above their mean.
_INTERPOLATED_MEDIAN_ROWS = [(0.0, 1.0, None), (0.68, 2.0, None), (5.87, 3.0, None)]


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


def _generated_rows(rng: random.Random) -> list[tuple[float, float | None, str | None]]:
    """Draw one series as (time, value, value condition) rows in time order."""
    length = rng.choice([0, 1, 2, 9, 10, 11, 40, 41, 120, 400])
    cadence = rng.choice(("regular", "jittered", "duplicates"))
    shape = rng.choice(("ties", "constant", "noise", "infinite"))
    unavailable_rate = rng.choice((0.0, 0.0, 0.05, 0.3))
    gap_rate = rng.choice((0.0, 0.02))
    rows: list[tuple[float, float | None, str | None]] = []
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
            runs: list[tuple[Run, int]] = []
            for index in range(_SERIES_COUNT):
                run = Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name=f"Channel decimation {index}",
                    status="completed",
                )
                db.add(run)
                db.flush()
                rows = _generated_rows(rng) if index else _INTERPOLATED_MEDIAN_ROWS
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
                runs.append((run, rng.choice((10, 11, 12, 40, 1000))))
            establish_scientific_read_fixture(db, run_ids=[run.id for run, _ in runs])
            db.commit()

            reasons_seen: set[str | None] = set()
            decimated_count = 0
            interpolated_medians = 0
            for run, max_points in runs:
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

                reasons_seen.update(decimated.gap_reasons)
                reasons_seen.add(decimated.terminal_gap_reason)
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

            assert {"cadence", "source_unavailable"} <= reasons_seen
            assert decimated_count >= 5
            assert interpolated_medians >= 1
    finally:
        engine.dispose()
