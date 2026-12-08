"""One measurement per metric and instant within an ingestion generation."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import migrated_engine as migrated_engine

INDEX_NAME = "uq_measurements_generation_acquisition_metric_instant"

WORKSPACE = "00000000-0000-4000-8000-000000000099"
METRIC = "68800000-0000-4000-8000-0000000000a1"
RUN = "68800000-0000-4000-8000-0000000000a2"
SOURCE = "68800000-0000-4000-8000-0000000000a3"
JOB = "68800000-0000-4000-8000-0000000000a4"
METRIC_CODE = "dup-ts-probe"
ACQUISITION = "68800000-0000-4000-8000-0000000000a5"

_LINEAGE_SQL = f"""
INSERT INTO measurement_types (id, code, name)
VALUES ('{METRIC}', '{METRIC_CODE}', 'Duplicate timestamp probe');
INSERT INTO runs (id, workspace_id, name, status)
VALUES ('{RUN}', '{WORKSPACE}', 'duplicate instant run', 'completed');
INSERT INTO data_sources (id, workspace_id, run_id, source_type)
VALUES ('{SOURCE}', '{WORKSPACE}', '{RUN}', 'csv_upload');
INSERT INTO ingestion_jobs (id, data_source_id, status, completed_at)
VALUES ('{JOB}', '{SOURCE}', 'completed', now());
INSERT INTO acquisitions (id, workspace_id, run_id, source_kind, identity_status, native_origin)
VALUES ('{ACQUISITION}', '{WORKSPACE}', '{RUN}', 'timeseries', 'recorded',
        '{{"schema_version": 1, "kind": "source_relative"}}');
"""

_MEASUREMENT_SQL = f"""
INSERT INTO measurements
    (workspace_id, run_id, measurement_type_id, time_hours, ts_utc,
     value_numeric, quality, ingestion_job_id, acquisition_id, observation_origin)
VALUES ('{WORKSPACE}', '{RUN}', '{METRIC}', :time_hours, :ts_utc,
    :value, 'good', '{JOB}', '{ACQUISITION}',
    '{{"kind": "unknown"}}')
"""


def _seed_lineage(engine) -> None:
    with engine.begin() as connection:
        connection.execute(text(_LINEAGE_SQL))


def _add_measurement(connection, *, time_hours: float, ts_utc: str | None, value: float) -> None:
    connection.execute(
        text(_MEASUREMENT_SQL),
        {"time_hours": time_hours, "ts_utc": ts_utc, "value": value},
    )


@pytest.mark.integration
def test_index_refuses_a_new_duplicate_instant_but_allows_duplicate_relative_times(migrated_engine):
    engine = migrated_engine
    _seed_lineage(engine)
    with engine.begin() as connection:
        _add_measurement(connection, time_hours=0.0, ts_utc="2025-01-15T08:00:00Z", value=0.10)
        _add_measurement(connection, time_hours=0.5, ts_utc=None, value=0.20)
        _add_measurement(connection, time_hours=0.5, ts_utc=None, value=0.20)

    with engine.connect() as connection, connection.begin():
        with pytest.raises(IntegrityError, match=INDEX_NAME):
            _add_measurement(connection, time_hours=0.0, ts_utc="2025-01-15T08:00:00Z", value=0.30)
