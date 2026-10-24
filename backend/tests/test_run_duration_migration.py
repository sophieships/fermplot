"""Revision run_duration_20261022_01 backfills the duration a boundary refresh writes."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models.domain import Run
from app.services.run_temporal_boundaries import refresh_run_temporal_boundaries
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "interp_options_20261015_01"
DURATION_REVISION = "run_duration_20261022_01"

ORIGIN = "2025-01-01T00:00:00Z"
# name: (origin, stored start, stored end)
TIMED_RUNS = {
    "timed": (ORIGIN, ORIGIN, "2025-01-02T06:30:00Z"),
    "reversed": ("2025-01-02T00:00:00Z", "2025-01-02T00:00:00Z", "2025-01-02T00:00:00Z"),
    "origin_without_boundaries": (ORIGIN, None, None),
    "origin_without_timestamps": (ORIGIN, ORIGIN, ORIGIN),
    "start_after_origin": (ORIGIN, "2025-01-01T06:00:00Z", "2025-01-02T00:00:00Z"),
}
RELATIVE_RUNS = ("relative", "negative_only", "nan_and_finite", "lone_zero", "all_bad", "empty")
# name, time_hours, ts_utc, quality
MEASUREMENTS = (
    ("timed", 30.5, "2025-01-02T06:30:00Z", "good"),
    ("reversed", 0.0, "2025-01-01T00:00:00Z", "good"),
    ("origin_without_boundaries", 12.0, "2025-01-01T12:00:00Z", "good"),
    ("origin_without_boundaries", 24.0, "2025-01-02T00:00:00Z", "bad"),
    ("origin_without_timestamps", 10.0, None, "good"),
    ("start_after_origin", 24.0, "2025-01-02T00:00:00Z", "good"),
    ("relative", 5.0, None, "good"),
    ("relative", 48.0, None, "suspect"),
    ("relative", 60.0, None, "bad"),
    ("negative_only", -3.0, None, "good"),
    ("nan_and_finite", float("nan"), None, "good"),
    ("nan_and_finite", 10.0, None, "good"),
    ("nan_and_finite", 7.0, None, "suspect"),
    ("lone_zero", 0.0, None, "good"),
    ("all_bad", 12.0, None, "bad"),
)
EXPECTED = {
    "timed": 30.5,
    "reversed": None,
    "origin_without_boundaries": 24.0,
    "origin_without_timestamps": None,
    "start_after_origin": 24.0,
    "relative": 48.0,
    "negative_only": None,
    "nan_and_finite": 10.0,
    "lone_zero": 0.0,
    "all_bad": None,
    "empty": None,
}


def _seed_runs(engine) -> dict[str, object]:
    """Seed runs with and without an origin, each named by the case it covers."""
    ids = {name: uuid4() for name in (*TIMED_RUNS, *RELATIVE_RUNS)}
    with engine.begin() as connection:
        workspace_id = connection.execute(
            text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
        ).scalar_one()
        type_id = connection.execute(
            text(
                "INSERT INTO measurement_types (code, name, current_version) "
                "VALUES ('duration_backfill', 'Duration backfill', 1) RETURNING id"
            )
        ).scalar_one()
        for name, (origin, start, end) in TIMED_RUNS.items():
            connection.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name, origin_ts_utc, origin_kind, "
                    "run_start_ts_utc, run_end_ts_utc) "
                    "VALUES (:id, :workspace_id, :name, :origin, 'declared', :start, :end)"
                ),
                {"id": ids[name], "workspace_id": workspace_id, "name": name,
                 "origin": origin, "start": start, "end": end},
            )
        for name in RELATIVE_RUNS:
            connection.execute(
                text("INSERT INTO runs (id, workspace_id, name) VALUES (:id, :workspace_id, :name)"),
                {"id": ids[name], "workspace_id": workspace_id, "name": name},
            )
        for name, hours, ts_utc, quality in MEASUREMENTS:
            connection.execute(
                text(
                    "INSERT INTO measurements (workspace_id, run_id, measurement_type_id, "
                    "time_hours, ts_utc, value_numeric, quality) "
                    "VALUES (:workspace_id, :run_id, :type_id, :hours, :ts_utc, 1.0, :quality)"
                ),
                {"workspace_id": workspace_id, "run_id": ids[name], "type_id": type_id,
                 "hours": hours, "ts_utc": ts_utc, "quality": quality},
            )
    return ids


def _durations(engine, ids) -> dict[str, float | None]:
    with engine.connect() as connection:
        rows = dict(
            connection.execute(text("SELECT id, duration_hours FROM runs")).tuples().all()
        )
    return {name: rows[run_id] for name, run_id in ids.items()}


def _refreshed_durations(engine, ids) -> dict[str, float | None]:
    with Session(engine) as db:
        refreshed = {}
        for name, run_id in ids.items():
            run = db.get(Run, run_id)
            refresh_run_temporal_boundaries(db, run)
            refreshed[name] = run.duration_hours
        db.rollback()
    return refreshed


def test_backfill_writes_what_a_boundary_refresh_writes(guarded_database):
    target = prepared_target(guarded_database, "run_duration", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        ids = _seed_runs(engine)

        upgrade = _alembic(target, "upgrade", DURATION_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _durations(engine, ids) == EXPECTED
        assert _refreshed_durations(engine, ids) == EXPECTED

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", DURATION_REVISION)
        assert again.returncode == 0, again.stderr
        assert _durations(engine, ids) == EXPECTED
    finally:
        engine.dispose()
