"""Database enforcement of finite measurement coordinates and values."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _refused, postgres_error
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

INFINITY_CONSTRAINED_TABLES = (
    "measurement_channels",
    "measurements",
    "measurements_normalized",
    "measurements_raw",
)


def _insert_probe_measurement(
    connection, workspace_id, type_id, *, time_hours, value, condition=None
):
    return connection.scalar(
        text("""
            INSERT INTO measurements
                (workspace_id, measurement_type_id, time_hours, value_numeric, value_condition)
            VALUES (:workspace_id, :type_id, :time_hours, :value, :condition)
            RETURNING id
        """),
        {
            "workspace_id": workspace_id,
            "type_id": type_id,
            "time_hours": time_hours,
            "value": value,
            "condition": condition or "finite",
        },
    )


def test_measurements_refuse_infinity_and_keep_nan(migrated_engine):
    engine = migrated_engine
    with engine.begin() as connection:
        workspace_id = connection.execute(
            text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
        ).scalar_one()
        type_id = connection.execute(
            text(
                """
                INSERT INTO measurement_types (code, name)
                VALUES ('infinity_probe', 'Infinity probe')
                RETURNING id
                """
            )
        ).scalar_one()
    with engine.connect() as connection:
        constrained = set(
            connection.execute(
                text(
                    """
                    SELECT conrelid::regclass::text
                    FROM pg_constraint
                    WHERE contype = 'c' AND conname LIKE 'chk\\_%\\_not\\_infinite'
                    """
                )
            ).scalars()
        )
    assert constrained == set(INFINITY_CONSTRAINED_TABLES)

    for label, time_hours, value, constraint in (
        ("value", "5.0", "Infinity", "chk_measurements_value_numeric_not_infinite"),
        ("negative value", "5.0", "-Infinity", "chk_measurements_value_numeric_not_infinite"),
        ("time", "Infinity", "5.0", "chk_measurements_time_hours_not_infinite"),
    ):
        with pytest.raises(IntegrityError) as rejected:
            with engine.begin() as connection:
                _insert_probe_measurement(
                    connection,
                    workspace_id,
                    type_id,
                    time_hours=time_hours,
                    value=value,
                )
        assert postgres_error(rejected.value).sqlstate == "23514", label
        assert postgres_error(rejected.value).diag.constraint_name == constraint, label

    # The comparisons reject both infinities without catching NaN, which the
    # run-data selection contract still expects to find stored.
    with engine.begin() as connection:
        _insert_probe_measurement(
            connection, workspace_id, type_id, time_hours="6.0", value="NaN", condition="nan"
        )


def test_nan_cannot_be_labelled_finite_in_a_curated_reading(migrated_engine):
    with migrated_engine.begin() as connection:
        workspace = connection.scalar(text("SELECT id FROM workspaces ORDER BY slug LIMIT 1"))
        metric = connection.scalar(text("SELECT id FROM measurement_types ORDER BY code LIMIT 1"))
        reading = _insert_probe_measurement(
            connection, workspace, metric, time_hours=1.0, value=float("nan"), condition="nan"
        )

    with pytest.raises(IntegrityError, match="chk_measurements_value_condition_numeric"):
        with migrated_engine.begin() as connection:
            connection.execute(
                text("UPDATE measurements SET value_condition = 'finite' WHERE id = :id"),
                {"id": reading},
            )


@pytest.mark.parametrize("table", ["measurements_raw", "measurements_normalized"])
def test_ingestion_measurements_refuse_infinite_values(migrated_engine, table):
    with migrated_engine.begin() as connection:
        readings = (
            connection.execute(
                text("""
                WITH probe_run AS (
                    INSERT INTO runs (workspace_id, name)
                    SELECT id, 'Infinity probe' FROM workspaces ORDER BY slug LIMIT 1
                    RETURNING id, workspace_id
                ), probe_source AS (
                    INSERT INTO data_sources (workspace_id, run_id, source_type)
                    SELECT workspace_id, id, 'csv_upload' FROM probe_run
                    RETURNING id
                ), probe_job AS (
                    INSERT INTO ingestion_jobs (data_source_id, status, completed_at)
                    SELECT id, 'completed', now() FROM probe_source
                    RETURNING id, data_source_id
                ), probe_raw AS (
                    INSERT INTO measurements_raw
                        (job_id, data_source_id, row_index, column_name, time_hours, value_numeric)
                    SELECT id, data_source_id, 0, 'pH', 1, 7 FROM probe_job
                    RETURNING id, job_id, data_source_id
                )
                INSERT INTO measurements_normalized
                    (raw_measurement_id, job_id, data_source_id, measurement_type_id,
                     time_hours, value_numeric)
                SELECT id, job_id, data_source_id,
                       (SELECT id FROM measurement_types ORDER BY code LIMIT 1), 1, 7
                FROM probe_raw
                RETURNING raw_measurement_id AS measurements_raw, id AS measurements_normalized
            """)
            )
            .mappings()
            .one()
        )

    for value in (float("inf"), float("-inf")):
        assert _refused(
            migrated_engine,
            f"UPDATE {table} SET value_numeric = :value WHERE id = :id",
            {"value": value, "id": readings[table]},
        ) == ("23514", f"chk_{table}_value_numeric_not_infinite")


def test_the_database_refuses_unknown_run_lifecycle_states(migrated_engine):
    with pytest.raises(IntegrityError, match="chk_runs_status"):
        with migrated_engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO runs (workspace_id, name, status)
                SELECT id, 'Unknown status', 'bogus' FROM workspaces ORDER BY slug LIMIT 1
            """)
            )
