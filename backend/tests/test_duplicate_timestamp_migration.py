"""Revision dup_ts_index_20260904_01: one metric per instant per ingestion generation."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "run_origin_20260903_01"
INDEX_REVISION = "dup_ts_index_20260904_01"
INDEX_NAME = "uq_measurements_generation_metric_instant"

WORKSPACE = "00000000-0000-4000-8000-000000000099"
METRIC = "68800000-0000-4000-8000-0000000000a1"
RUN = "68800000-0000-4000-8000-0000000000a2"
SOURCE = "68800000-0000-4000-8000-0000000000a3"
JOB = "68800000-0000-4000-8000-0000000000a4"
METRIC_CODE = "dup-ts-probe"

_LINEAGE_SQL = f"""
INSERT INTO measurement_types (id, code, name)
VALUES ('{METRIC}', '{METRIC_CODE}', 'Duplicate timestamp probe');
INSERT INTO runs (id, workspace_id, name, status)
VALUES ('{RUN}', '{WORKSPACE}', 'duplicate instant run', 'completed');
INSERT INTO data_sources (id, workspace_id, run_id, source_type)
VALUES ('{SOURCE}', '{WORKSPACE}', '{RUN}', 'csv_upload');
INSERT INTO ingestion_jobs (id, data_source_id, status)
VALUES ('{JOB}', '{SOURCE}', 'completed');
"""

_MEASUREMENT_SQL = f"""
INSERT INTO measurements
    (workspace_id, run_id, measurement_type_id, time_hours, ts_utc,
     value_numeric, quality, ingestion_job_id)
VALUES ('{WORKSPACE}', '{RUN}', '{METRIC}', :time_hours, :ts_utc,
        :value, 'good', '{JOB}')
"""


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def _seed_lineage(engine) -> None:
    with engine.begin() as connection:
        connection.execute(text(_LINEAGE_SQL))


def _add_measurement(connection, *, time_hours: float, ts_utc: str | None, value: float) -> None:
    connection.execute(
        text(_MEASUREMENT_SQL),
        {"time_hours": time_hours, "ts_utc": ts_utc, "value": value},
    )


def _index_exists(connection) -> bool:
    return bool(
        connection.execute(
            text("SELECT to_regclass(:name)"), {"name": f"public.{INDEX_NAME}"}
        ).scalar()
    )


def _prepared_target(guarded_database, suffix: str):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_{suffix}"
    )
    reset_test_database(target)
    previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
    assert previous.returncode == 0, previous.stderr
    return target


@pytest.mark.integration
def test_upgrade_refuses_an_existing_duplicate_instant_and_changes_nothing(guarded_database):
    target = _prepared_target(guarded_database, "dup_ts_refusal")
    engine = create_engine(target.migration_database_url)
    try:
        _seed_lineage(engine)
        with engine.begin() as connection:
            _add_measurement(
                connection, time_hours=0.0, ts_utc="2025-01-15T08:00:00Z", value=0.10
            )
            _add_measurement(
                connection, time_hours=0.0, ts_utc="2025-01-15T08:00:00Z", value=0.30
            )

        head = _alembic(target, "upgrade", INDEX_REVISION)

        assert head.returncode != 0
        assert "one metric at one instant more than once" in head.stderr
        assert JOB in head.stderr and METRIC_CODE in head.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == PREVIOUS_REVISION
            )
            assert _index_exists(connection) is False
            # The refusal keeps both observations: no migration decides which one was real.
            assert (
                connection.execute(
                    text("SELECT count(*) FROM measurements WHERE ts_utc IS NOT NULL")
                ).scalar_one()
                == 2
            )
    finally:
        engine.dispose()


@pytest.mark.integration
def test_index_refuses_a_new_duplicate_instant_but_allows_duplicate_relative_times(
    guarded_database,
):
    target = _prepared_target(guarded_database, "dup_ts_index")
    engine = create_engine(target.migration_database_url)
    try:
        _seed_lineage(engine)
        head = _alembic(target, "upgrade", INDEX_REVISION)
        assert head.returncode == 0, head.stderr

        with engine.begin() as connection:
            assert _index_exists(connection) is True
            _add_measurement(
                connection, time_hours=0.0, ts_utc="2025-01-15T08:00:00Z", value=0.10
            )
            _add_measurement(connection, time_hours=0.5, ts_utc=None, value=0.20)
            _add_measurement(connection, time_hours=0.5, ts_utc=None, value=0.20)

        with engine.connect() as connection, connection.begin():
            with pytest.raises(IntegrityError, match=INDEX_NAME):
                _add_measurement(
                    connection, time_hours=0.0, ts_utc="2025-01-15T08:00:00Z", value=0.30
                )

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert _index_exists(connection) is False
    finally:
        engine.dispose()
