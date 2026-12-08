"""Revision record_stamps_tz_20261122_01 reads each naive record stamp as a UTC instant."""

from contextlib import ExitStack
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text

from tests.migration_fixtures import (
    _alembic,
    alembic_config,
    force_session_timezone,
    prepared_target,
)

pytestmark = pytest.mark.integration

_TABLES = ("samples", "assay_results", "process_phases")
_WRITTEN = datetime(2025, 2, 19, 20)  # noqa: DTZ001 - the columns before the revision are naive
_ROWS = (
    "INSERT INTO measurement_types (id, code, name) "
    "VALUES (:metric, 'stamp_probe', 'Stamp probe');"
    "INSERT INTO runs (id, workspace_id, name) "
    "SELECT :run, id, 'Stamp migration' FROM workspaces ORDER BY slug LIMIT 1;"
    "INSERT INTO samples (id, run_id, sample_code, sample_time_hours, created_at, updated_at) "
    "VALUES (:sample, :run, 'S-1', 0, :written, :written);"
    "INSERT INTO assay_results (sample_id, run_id, measurement_type_id, value_numeric, "
    "created_at, updated_at) VALUES (:sample, :run, :metric, 1, :written, :written);"
    "INSERT INTO process_phases (run_id, phase_type, start_time_hours, created_at, updated_at) "
    "VALUES (:run, 'production', 1, :written, :written)"
)


def _revisions(target) -> tuple[str, str]:
    """Return the record stamp revision and its parent, found by file name."""
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script
        for script in scripts.walk_revisions()
        if script.path.endswith("_record_stamps_timestamptz.py")
    ]
    return script.revision, script.down_revision


def _stamps(engine) -> set:
    with engine.connect() as connection:
        return {
            stamp
            for table in _TABLES
            for row in connection.execute(text(f"SELECT created_at, updated_at FROM {table}"))
            for stamp in row
        }


def test_a_naive_stamp_becomes_the_utc_instant_whatever_the_session_zone(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "record_stamps", previous)
    engine = create_engine(target.migration_database_url)
    with force_session_timezone(Engine, "America/New_York"), ExitStack() as cleanup:
        cleanup.callback(engine.dispose)
        with engine.begin() as connection:
            assert connection.execute(text("SHOW TimeZone")).scalar_one() == "America/New_York"
            ids = {"metric": uuid4(), "run": uuid4(), "sample": uuid4(), "written": _WRITTEN}
            for statement in _ROWS.split(";"):
                connection.execute(text(statement), ids)

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _stamps(engine) == {datetime(2025, 2, 19, 20, tzinfo=UTC)}
        with engine.begin() as connection:
            assert connection.execute(
                text(
                    "INSERT INTO samples (run_id, sample_code, sample_time_hours) "
                    "VALUES (:run, 'S-2', 1) RETURNING created_at = now() AND updated_at = now()"
                ),
                ids,
            ).scalar_one()
            connection.execute(text("DELETE FROM samples WHERE sample_code = 'S-2'"))

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        assert _stamps(engine) == {_WRITTEN}
        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        assert _stamps(engine) == {datetime(2025, 2, 19, 20, tzinfo=UTC)}
        checked = _alembic(target, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
