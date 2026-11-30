"""Revision value_condition_20261015_01 classifies existing raw and normalized values."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _alembic, prepared_target

PREVIOUS_REVISION = "source_fp_index_20261014_01"
CONDITION_REVISION = "value_condition_20261015_01"


@pytest.mark.integration
def test_existing_values_backfill_finite_and_null_values_backfill_blank(guarded_database):
    target = prepared_target(guarded_database, "value_condition", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            metric_id = connection.execute(
                text(
                    "INSERT INTO measurement_types (code, name, data_type) "
                    "VALUES ('value_condition_probe', 'Value condition probe', 'numeric') "
                    "RETURNING id"
                )
            ).scalar_one()
            run_id = connection.execute(
                text(
                    "INSERT INTO runs (workspace_id, name) "
                    "VALUES (:workspace_id, 'Value condition run') RETURNING id"
                ),
                {"workspace_id": workspace_id},
            ).scalar_one()
            source_id = connection.execute(
                text(
                    "INSERT INTO data_sources (workspace_id, run_id, source_type, source_name) "
                    "VALUES (:workspace_id, :run_id, 'csv_upload', 'condition.csv') RETURNING id"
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
            for row_index, value in ((0, 13.2), (1, None)):
                raw_id = connection.execute(
                    text(
                        "INSERT INTO measurements_raw "
                        "(job_id, data_source_id, row_index, column_name, time_hours, "
                        "value_numeric) "
                        "VALUES (:job_id, :source_id, :row_index, 'OD 600', :row_index, :value) "
                        "RETURNING id"
                    ),
                    {
                        "job_id": job_id,
                        "source_id": source_id,
                        "row_index": row_index,
                        "value": value,
                    },
                ).scalar_one()
                connection.execute(
                    text(
                        "INSERT INTO measurements_normalized "
                        "(raw_measurement_id, job_id, data_source_id, measurement_type_id, "
                        "time_hours, value_numeric) "
                        "VALUES (:raw_id, :job_id, :source_id, :metric_id, :row_index, :value)"
                    ),
                    {
                        "raw_id": raw_id,
                        "job_id": job_id,
                        "source_id": source_id,
                        "metric_id": metric_id,
                        "row_index": row_index,
                        "value": value,
                    },
                )

        upgraded = _alembic(target, "upgrade", CONDITION_REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.connect() as connection:
            for table in ("measurements_raw", "measurements_normalized"):
                conditions = connection.execute(
                    text(
                        f"SELECT value_numeric, value_condition FROM {table} "
                        "WHERE data_source_id = :source_id ORDER BY time_hours"
                    ),
                    {"source_id": source_id},
                ).all()
                assert [tuple(row) for row in conditions] == [(13.2, "finite"), (None, "blank")]
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE measurements_raw SET value_condition = 'finite' "
                        "WHERE data_source_id = :source_id AND value_numeric IS NULL"
                    ),
                    {"source_id": source_id},
                )
    finally:
        engine.dispose()
