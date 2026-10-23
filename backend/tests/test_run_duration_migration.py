"""Revision run_duration_20261022_01 backfills one stored duration per run."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "interp_options_20261015_01"
DURATION_REVISION = "run_duration_20261022_01"


def _seed_runs(engine) -> dict[str, object]:
    """Seed runs with and without an origin, each named by the case it covers."""
    ids = {name: uuid4() for name in ("timed", "reversed", "relative", "all_bad", "empty")}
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
        for name, start, end in (
            ("timed", "2025-01-01T00:00:00Z", "2025-01-02T06:30:00Z"),
            ("reversed", "2025-01-02T00:00:00Z", "2025-01-01T00:00:00Z"),
        ):
            connection.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name, origin_ts_utc, origin_kind, "
                    "run_start_ts_utc, run_end_ts_utc) "
                    "VALUES (:id, :workspace_id, :name, :start, 'declared', :start, :end)"
                ),
                {"id": ids[name], "workspace_id": workspace_id, "name": name,
                 "start": start, "end": end},
            )
        for name in ("relative", "all_bad", "empty"):
            connection.execute(
                text("INSERT INTO runs (id, workspace_id, name) VALUES (:id, :workspace_id, :name)"),
                {"id": ids[name], "workspace_id": workspace_id, "name": name},
            )
        for name, hours, quality in (
            ("timed", 90.0, "good"),
            ("relative", 5.0, "good"),
            ("relative", 48.0, "suspect"),
            ("relative", 60.0, "bad"),
            ("all_bad", 12.0, "bad"),
        ):
            connection.execute(
                text(
                    "INSERT INTO measurements (workspace_id, run_id, measurement_type_id, "
                    "time_hours, value_numeric, quality) "
                    "VALUES (:workspace_id, :run_id, :type_id, :hours, 1.0, :quality)"
                ),
                {"workspace_id": workspace_id, "run_id": ids[name], "type_id": type_id,
                 "hours": hours, "quality": quality},
            )
    return ids


def _durations(engine, ids) -> dict[str, float | None]:
    with engine.connect() as connection:
        rows = dict(
            connection.execute(text("SELECT id, duration_hours FROM runs")).tuples().all()
        )
    return {name: rows[run_id] for name, run_id in ids.items()}


def test_backfill_keeps_timed_spans_and_measures_relative_runs_from_zero(guarded_database):
    target = prepared_target(guarded_database, "run_duration", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        ids = _seed_runs(engine)

        upgrade = _alembic(target, "upgrade", DURATION_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        expected = {
            "timed": 30.5,
            "reversed": None,
            "relative": 48.0,
            "all_bad": None,
            "empty": None,
        }
        assert _durations(engine, ids) == expected

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", DURATION_REVISION)
        assert again.returncode == 0, again.stderr
        assert _durations(engine, ids) == expected
    finally:
        engine.dispose()
