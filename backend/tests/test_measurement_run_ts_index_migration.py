"""Revision run_ts_index_20261014_01: a run's latest absolute timestamp is one index lookup (#1254)."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import Run, Workspace
from app.services.run_temporal_boundaries import refresh_run_temporal_boundaries
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "metric_sentence_case_20261014_01"
INDEX_REVISION = "run_ts_index_20261014_01"

_INDEX_STATE = text(
    """
    SELECT c.oid, i.indisvalid
    FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid
    WHERE c.relname = 'idx_measurements_run_id_ts_utc'
    """
)


def _index_state(engine) -> list[tuple[int, bool]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(_INDEX_STATE)]


def _stamped(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _seed_two_runs(engine, *, minutes: int) -> UUID:
    """Seed two runs with one reading a minute, the older from 2025-01-01, the newer from 2025-02-01.

    Returns the older run's id.
    """
    workspace_id, older_run_id, newer_run_id = uuid4(), uuid4(), uuid4()
    origin = datetime(2025, 1, 1, tzinfo=timezone.utc)
    with Session(engine) as session:
        session.add(Workspace(id=workspace_id, slug=f"run-ts-{workspace_id}", name="Run ts"))
        session.flush()
        for run_id in (older_run_id, newer_run_id):
            session.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name, origin_ts_utc, origin_kind) "
                    "VALUES (:id, :workspace_id, 'Run', :origin, 'derived')"
                ),
                {"id": run_id, "workspace_id": workspace_id, "origin": origin},
            )
        type_id = session.execute(
            text(
                "INSERT INTO measurement_types (code, name, current_version) "
                "VALUES (:code, 'Run ts metric', 1) RETURNING id"
            ),
            {"code": f"run_ts_{workspace_id.hex[:12]}"},
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO measurements (
                    workspace_id, run_id, measurement_type_id, time_hours, value_numeric, ts_utc
                )
                SELECT :workspace_id, run.id, :type_id, minute / 60.0, minute,
                       run.start + minute * interval '1 minute'
                FROM (VALUES (CAST(:older AS uuid), TIMESTAMPTZ '2025-01-01 00:00:00+00'),
                             (CAST(:newer AS uuid), TIMESTAMPTZ '2025-02-01 00:00:00+00'))
                     AS run(id, start),
                     generate_series(0, :last_minute) AS minute
                """
            ),
            {"workspace_id": workspace_id, "type_id": type_id, "older": older_run_id,
             "newer": newer_run_id, "last_minute": minutes - 1},
        )
        session.commit()
    return older_run_id


def test_upgrade_builds_the_index_and_downgrade_drops_it(guarded_database):
    target = prepared_target(guarded_database, "run_ts_index", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        assert _index_state(engine) == []

        upgrade = _alembic(target, "upgrade", INDEX_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        [(_, valid)] = _index_state(engine)
        assert valid is True
        assert _stamped(engine) == INDEX_REVISION

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert _index_state(engine) == []
        assert _stamped(engine) == PREVIOUS_REVISION
    finally:
        engine.dispose()


def test_upgrade_keeps_a_valid_index_already_built_by_hand_under_the_same_name(guarded_database):
    target = prepared_target(guarded_database, "run_ts_index_existing", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("CREATE INDEX idx_measurements_run_id_ts_utc ON measurements (run_id, ts_utc)")
            )
        [(hand_built_oid, _)] = _index_state(engine)

        upgrade = _alembic(target, "upgrade", INDEX_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _index_state(engine) == [(hand_built_oid, True)]
        assert _stamped(engine) == INDEX_REVISION
    finally:
        engine.dispose()


def test_upgrade_rebuilds_an_invalid_index_left_by_a_failed_concurrent_build(guarded_database):
    target = prepared_target(guarded_database, "run_ts_index_invalid", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        older_run_id = _seed_two_runs(engine, minutes=1)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO measurements (workspace_id, run_id, measurement_type_id, "
                    "time_hours, value_numeric, ts_utc) "
                    "SELECT workspace_id, run_id, measurement_type_id, time_hours, 2, ts_utc "
                    "FROM measurements WHERE run_id = :run_id"
                ),
                {"run_id": older_run_id},
            )
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX CONCURRENTLY idx_measurements_run_id_ts_utc "
                        "ON measurements (run_id, ts_utc)"
                    )
                )
        [(invalid_oid, invalid_valid)] = _index_state(engine)
        assert invalid_valid is False

        upgrade = _alembic(target, "upgrade", INDEX_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        [(oid, valid)] = _index_state(engine)
        assert oid != invalid_oid
        assert valid is True
        assert _stamped(engine) == INDEX_REVISION
    finally:
        engine.dispose()


def test_refused_downgrade_below_the_revision_keeps_its_index_and_stamp(guarded_database):
    target = prepared_target(guarded_database, "run_ts_index_refused", INDEX_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        [(oid, _)] = _index_state(engine)

        downgrade = _alembic(target, "downgrade", "base")
        assert downgrade.returncode != 0
        assert "Scientific response jobs cannot be downgraded" in downgrade.stderr
        assert _stamped(engine) == INDEX_REVISION
        assert _index_state(engine) == [(oid, True)]
    finally:
        engine.dispose()


def test_run_end_timestamp_is_read_through_the_run_ts_index(guarded_database):
    """An older run's maximum must not walk down the newer runs' timestamps."""
    engine = create_engine(guarded_database.migration_database_url)
    try:
        older_run_id = _seed_two_runs(engine, minutes=2000)
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql("ANALYZE measurements")

        statements: list[tuple[str, object]] = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            if "max(measurements.ts_utc)" in statement:
                statements.append((statement, parameters))

        event.listen(engine, "before_cursor_execute", capture)
        with Session(engine) as session:
            result = refresh_run_temporal_boundaries(
                session, session.get(Run, older_run_id), dry_run=True
            )
        event.remove(engine, "before_cursor_execute", capture)

        # Minute 1999 after 2025-01-01 00:00 is 2025-01-02 09:19.
        assert result.end_ts_utc == datetime(2025, 1, 2, 9, 19, tzinfo=timezone.utc)
        [(statement, parameters)] = statements
        with engine.connect() as connection:
            document = connection.exec_driver_sql(
                f"EXPLAIN (FORMAT JSON) {statement}", parameters
            ).scalar_one()
    finally:
        engine.dispose()

    scans = []
    nodes = [document[0]["Plan"]]
    while nodes:
        node = nodes.pop()
        if "Index Name" in node:
            scans.append(node["Index Name"])
        nodes.extend(node.get("Plans", []))
    assert scans == ["idx_measurements_run_id_ts_utc"], document
