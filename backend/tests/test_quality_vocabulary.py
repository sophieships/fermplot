"""Integration coverage for the locked measurement quality and validation-flag vocabulary."""

import json
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration
LEGACY_QUARANTINE_ID = "00000000-0000-4000-8000-000000000099"


def _seed_channel_dependencies(conn: sa.Connection) -> dict[str, str]:
    measurement_type_id = conn.execute(
        text("SELECT id FROM measurement_types ORDER BY code LIMIT 1")
    ).scalar_one()

    experiment_id = str(uuid4())
    run_id = str(uuid4())
    data_source_id = str(uuid4())
    job_id = str(uuid4())
    acquisition_id = str(uuid4())
    segment_id = str(uuid4())

    conn.execute(
        text("INSERT INTO experiments (id, workspace_id, name) VALUES (:id, :workspace_id, :name)"),
        {"id": experiment_id, "workspace_id": LEGACY_QUARANTINE_ID, "name": "quality contract"},
    )
    conn.execute(
        text(
            "INSERT INTO runs (id, workspace_id, experiment_id, name) "
            "VALUES (:id, :workspace_id, :experiment_id, :name)"
        ),
        {
            "id": run_id,
            "workspace_id": LEGACY_QUARANTINE_ID,
            "experiment_id": experiment_id,
            "name": "run-quality",
        },
    )
    conn.execute(
        text(
            "INSERT INTO data_sources "
            "(id, workspace_id, run_id, source_kind, source_type, source_name, checksum) "
            "VALUES (:id, :workspace_id, :run_id, 'timeseries', 'csv_upload', 'q.csv', :checksum)"
        ),
        {
            "id": data_source_id,
            "workspace_id": LEGACY_QUARANTINE_ID,
            "run_id": run_id,
            "checksum": uuid4().hex,
        },
    )
    conn.execute(
        text(
            "INSERT INTO ingestion_jobs (id, data_source_id, status, completed_at) "
            "VALUES (:id, :data_source_id, 'completed', CURRENT_TIMESTAMP)"
        ),
        {"id": job_id, "data_source_id": data_source_id},
    )
    conn.execute(
        text(
            "INSERT INTO acquisitions "
            "(id, workspace_id, run_id, source_kind, identity_status, native_origin) "
            "VALUES (:id, :workspace_id, :run_id, 'timeseries', 'recorded', "
            "jsonb_build_object('schema_version', 1, 'kind', 'source_relative'))"
        ),
        {"id": acquisition_id, "workspace_id": LEGACY_QUARANTINE_ID, "run_id": run_id},
    )
    conn.execute(
        text(
            "INSERT INTO acquisition_source_segments "
            "(id, workspace_id, run_id, data_source_id, acquisition_id, channel_kind, channel_key) "
            "VALUES (:id, :workspace_id, :run_id, :data_source_id, :acquisition_id, "
            "'parser_column', 'DO (%)')"
        ),
        {
            "id": segment_id,
            "workspace_id": LEGACY_QUARANTINE_ID,
            "run_id": run_id,
            "data_source_id": data_source_id,
            "acquisition_id": acquisition_id,
        },
    )
    return {
        "measurement_type_id": str(measurement_type_id),
        "data_source_id": data_source_id,
        "run_id": run_id,
        "workspace_id": LEGACY_QUARANTINE_ID,
        "job_id": job_id,
        "acquisition_id": acquisition_id,
        "segment_id": segment_id,
    }


def _insert_channel(
    conn: sa.Connection,
    deps: dict[str, str],
    *,
    quality: list[int] | None = None,
    flag_detail=None,
) -> str:
    channel_id = str(uuid4())
    conn.execute(
        text(
            """
            INSERT INTO measurement_channels (
                id, workspace_id, run_id, data_source_id, ingestion_job_id,
                acquisition_id, acquisition_source_segment_id, chunk_no,
                column_name, measurement_type_id, unit_resolution,
                time_hours, value, row_index, quality, flag_detail,
                point_count, first_time_hours, last_time_hours,
                min_value, max_value, last_value
            )
            VALUES (
                :id, :workspace_id, :run_id, :data_source_id, :job_id,
                :acquisition_id, :segment_id, 0,
                'DO (%)', :measurement_type_id, 'absent',
                ARRAY[0.0]::double precision[], ARRAY[100.0]::double precision[],
                ARRAY[0]::integer[], :quality, CAST(:flag_detail AS jsonb),
                1, 0.0, 0.0, 100.0, 100.0, 100.0
            )
            """
        ),
        {
            **deps,
            "id": channel_id,
            "quality": quality,
            "flag_detail": json.dumps(flag_detail) if flag_detail is not None else None,
        },
    )
    return channel_id


def test_channel_quality_codes_accept_valid_and_reject_out_of_range(guarded_database):
    engine = sa.create_engine(guarded_database.migration_database_url)
    try:
        with engine.begin() as conn:
            for code in (None, [0], [1], [2], [3]):
                _insert_channel(conn, _seed_channel_dependencies(conn), quality=code)
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                _insert_channel(conn, _seed_channel_dependencies(conn), quality=[4])
    finally:
        engine.dispose()


def test_validation_flags_function_enforces_flag_shape(guarded_database):
    engine = sa.create_engine(guarded_database.migration_database_url)
    try:
        with engine.connect() as conn:
            assert conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(NULL)")
            ).scalar_one()
            assert conn.execute(
                text("SELECT fermplot_validation_flags_are_valid('[]'::jsonb)")
            ).scalar_one()
            assert conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(CAST(:flags AS jsonb))"),
                {
                    "flags": json.dumps(
                        [
                            {
                                "rule": "above_range",
                                "severity": "warn",
                                "message": "Above range",
                                "params": {},
                            }
                        ]
                    )
                },
            ).scalar_one()
            assert not conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(CAST(:flags AS jsonb))"),
                {
                    "flags": json.dumps(
                        [
                            {
                                "rule": "above_range",
                                "severity": "warning",
                                "message": "Bad severity",
                                "params": {},
                            }
                        ]
                    )
                },
            ).scalar_one()
            assert not conn.execute(
                text("SELECT fermplot_validation_flags_are_valid(CAST(:flags AS jsonb))"),
                {"flags": json.dumps({"above_range": {"value": 100.0, "max": 50.0}})},
            ).scalar_one()
    finally:
        engine.dispose()
