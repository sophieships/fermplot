"""Revision run_ts_index_20261014_01: a run's latest absolute timestamp is one index lookup (#1254)."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from app.models.domain import Run, Workspace
from app.services.run_temporal_boundaries import refresh_run_temporal_boundaries
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "metric_sentence_case_20261014_01"
INDEX_REVISION = "run_ts_index_20261014_01"

_INDEX_STATE = text(
    """
    SELECT c.oid, i.indisvalid, pg_get_indexdef(c.oid) AS definition
    FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid
    WHERE c.relname = 'idx_measurements_run_id_ts_utc'
    """
)


def _index_state(engine) -> list:
    with engine.connect() as connection:
        return connection.execute(_INDEX_STATE).all()


def _stamped(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_upgrade_builds_the_index_and_downgrade_drops_it(guarded_database):
    target = prepared_target(guarded_database, "run_ts_index", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        assert _index_state(engine) == []

        upgrade = _alembic(target, "upgrade", INDEX_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        [(_, valid, definition)] = _index_state(engine)
        assert valid is True
        assert definition == (
            "CREATE INDEX idx_measurements_run_id_ts_utc ON public.measurements "
            "USING btree (run_id, ts_utc)"
        )
        assert _stamped(engine) == INDEX_REVISION

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert _index_state(engine) == []
        assert _stamped(engine) == PREVIOUS_REVISION
    finally:
        engine.dispose()


def test_upgrade_keeps_an_index_already_built_by_hand_under_the_same_name(guarded_database):
    target = prepared_target(guarded_database, "run_ts_index_existing", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("CREATE INDEX idx_measurements_run_id_ts_utc ON measurements (run_id, ts_utc)")
            )
        [(hand_built_oid, _, _)] = _index_state(engine)

        upgrade = _alembic(target, "upgrade", INDEX_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        [(oid, valid, _)] = _index_state(engine)
        assert oid == hand_built_oid
        assert valid is True
        assert _stamped(engine) == INDEX_REVISION
    finally:
        engine.dispose()


def test_run_end_timestamp_is_read_through_the_run_ts_index(guarded_database):
    """An older run's maximum must not walk down the newer runs' timestamps."""
    engine = create_engine(guarded_database.migration_database_url)
    workspace_id, older_run_id, newer_run_id = uuid4(), uuid4(), uuid4()
    origin = datetime(2025, 1, 1, tzinfo=timezone.utc)
    try:
        with Session(engine) as session:
            session.add(Workspace(id=workspace_id, slug=f"run-ts-{workspace_id}", name="Run ts"))
            session.flush()
            session.add_all([
                Run(id=run_id, workspace_id=workspace_id, name="Run", origin_ts_utc=origin,
                    origin_kind="derived")
                for run_id in (older_run_id, newer_run_id)
            ])
            session.flush()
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
                         generate_series(0, 1999) AS minute
                    """
                ),
                {"workspace_id": workspace_id, "type_id": type_id,
                 "older": older_run_id, "newer": newer_run_id},
            )
            session.commit()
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
