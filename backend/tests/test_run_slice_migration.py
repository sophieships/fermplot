"""Revision run_slice_20261023_01 backfills the curated condition from lineage and locks run status."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "run_duration_20261022_01"
SLICE_REVISION = "run_slice_20261023_01"


def _seed(connection, *, run_status: str = "completed"):
    workspace_id = connection.execute(
        text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
    ).scalar_one()
    metric_id = connection.execute(
        text(
            "INSERT INTO measurement_types (code, name, data_type) "
            "VALUES ('run_slice_probe', 'Run slice probe', 'numeric') RETURNING id"
        )
    ).scalar_one()
    run_id = connection.execute(
        text(
            "INSERT INTO runs (workspace_id, name, status) "
            "VALUES (:workspace_id, 'Run slice run', :status) RETURNING id"
        ),
        {"workspace_id": workspace_id, "status": run_status},
    ).scalar_one()
    source_id = connection.execute(
        text(
            "INSERT INTO data_sources (workspace_id, run_id, source_type, source_name) "
            "VALUES (:workspace_id, :run_id, 'csv_upload', 'slice.csv') RETURNING id"
        ),
        {"workspace_id": workspace_id, "run_id": run_id},
    ).scalar_one()
    job_id = connection.execute(
        text(
            "INSERT INTO ingestion_jobs (data_source_id, status, completed_at) "
            "VALUES (:source_id, 'completed', now()) RETURNING id"
        ),
        {"source_id": source_id},
    ).scalar_one()
    normalized = {}
    for row_index, value, condition in ((0, 13.2, "finite"), (1, None, "blank")):
        raw_id = connection.execute(
            text(
                "INSERT INTO measurements_raw (job_id, data_source_id, row_index, column_name, "
                "time_hours, value_numeric, value_condition) "
                "VALUES (:job_id, :source_id, :row_index, 'OD 600', :row_index, :value, :condition) "
                "RETURNING id"
            ),
            {
                "job_id": job_id,
                "source_id": source_id,
                "row_index": row_index,
                "value": value,
                "condition": condition,
            },
        ).scalar_one()
        normalized[row_index] = connection.execute(
            text(
                "INSERT INTO measurements_normalized (raw_measurement_id, job_id, data_source_id, "
                "measurement_type_id, time_hours, value_numeric, value_condition) "
                "VALUES (:raw_id, :job_id, :source_id, :metric_id, :row_index, :value, :condition) "
                "RETURNING id"
            ),
            {
                "raw_id": raw_id,
                "job_id": job_id,
                "source_id": source_id,
                "metric_id": metric_id,
                "row_index": row_index,
                "value": value,
                "condition": condition,
            },
        ).scalar_one()
    # time_hours: (curated value, lineage)
    curated = {
        0.0: (13.2, normalized[0]),
        1.0: (float("nan"), normalized[1]),
        2.0: (float("nan"), None),
        3.0: (4.5, None),
    }
    for hours, (value, lineage) in curated.items():
        connection.execute(
            text(
                "INSERT INTO measurements (id, workspace_id, run_id, measurement_type_id, "
                "measurement_type_version, time_hours, value_numeric, quality, "
                "normalized_measurement_id) "
                "VALUES (:id, :workspace_id, :run_id, :metric_id, 1, :hours, :value, 'good', "
                ":lineage)"
            ),
            {
                "id": uuid4(),
                "workspace_id": workspace_id,
                "run_id": run_id,
                "metric_id": metric_id,
                "hours": hours,
                "value": value,
                "lineage": lineage,
            },
        )
    return run_id


def test_lineage_decides_the_curated_condition_and_the_checks_hold(guarded_database):
    target = prepared_target(guarded_database, "run_slice", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            run_id = _seed(connection)

        upgraded = _alembic(target, "upgrade", SLICE_REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.connect() as connection:
            conditions = connection.execute(
                text(
                    "SELECT time_hours, value_condition FROM measurements "
                    "WHERE run_id = :run_id ORDER BY time_hours"
                ),
                {"run_id": run_id},
            ).all()
        assert [tuple(row) for row in conditions] == [
            (0.0, "finite"),
            (1.0, "blank"),
            (2.0, "nan"),
            (3.0, "finite"),
        ]
        for statement in (
            "UPDATE measurements SET value_condition = 'finite' WHERE time_hours = 2.0",
            "UPDATE runs SET status = 'bogus' WHERE id = :run_id",
        ):
            with pytest.raises(IntegrityError), engine.begin() as connection:
                connection.execute(text(statement), {"run_id": run_id})

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
    finally:
        engine.dispose()


def test_a_run_outside_the_lifecycle_vocabulary_blocks_the_upgrade(guarded_database):
    target = prepared_target(guarded_database, "run_slice_bad_status", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            _seed(connection, run_status="active")

        upgraded = _alembic(target, "upgrade", SLICE_REVISION)

        assert upgraded.returncode != 0
        assert "chk_runs_status" in upgraded.stderr
    finally:
        engine.dispose()
