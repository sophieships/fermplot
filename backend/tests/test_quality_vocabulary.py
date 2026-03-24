"""Integration coverage for the locked measurement quality vocabulary."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ADMIN_DATABASE_URL = "postgresql+psycopg://fermplot:fermplot@localhost:5532/postgres"
QUALITY_VOCAB_REVISION = "b48bfe970d86"
QUALITY_VOCAB_DOWN_REVISION = "0010"
VALIDATION_FLAGS_REVISION = "d4b7818e1f2a"
VALIDATION_FLAGS_DOWN_REVISION = "a96d4ca3a8f1"


def _alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


@contextmanager
def _alembic_database_url(database_url: str):
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


def _upgrade(database_url: str, revision: str) -> None:
    with _alembic_database_url(database_url):
        command.upgrade(_alembic_config(database_url), revision)


@contextmanager
def _temporary_database():
    db_name = f"quality_vocab_{uuid4().hex}"
    admin_engine = sa.create_engine(ADMIN_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))

    database_url = f"postgresql+psycopg://fermplot:fermplot@localhost:5532/{db_name}"
    try:
        yield database_url
    finally:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    """
                    SELECT pg_terminate_backend(pid)
                    FROM pg_stat_activity
                    WHERE datname = :db_name AND pid <> pg_backend_pid()
                    """
                ),
                {"db_name": db_name},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        admin_engine.dispose()


def _seed_measurement_dependencies(conn: sa.Connection) -> dict[str, str]:
    measurement_type_id = conn.execute(
        text("SELECT id FROM measurement_types ORDER BY code LIMIT 1")
    ).scalar_one()

    experiment_id = str(uuid4())
    run_id = str(uuid4())
    data_source_id = str(uuid4())
    job_id = str(uuid4())
    raw_measurement_id = str(uuid4())

    conn.execute(
        text("INSERT INTO experiments (id, name) VALUES (:id, :name)"),
        {"id": experiment_id, "name": "quality contract test"},
    )
    conn.execute(
        text(
            """
            INSERT INTO runs (id, experiment_id, name)
            VALUES (:id, :experiment_id, :name)
            """
        ),
        {"id": run_id, "experiment_id": experiment_id, "name": "run-quality"},
    )
    conn.execute(
        text(
            """
            INSERT INTO data_sources (id, run_id, source_type, source_name, checksum)
            VALUES (:id, :run_id, :source_type, :source_name, :checksum)
            """
        ),
        {
            "id": data_source_id,
            "run_id": run_id,
            "source_type": "csv_upload",
            "source_name": "quality.csv",
            "checksum": uuid4().hex,
        },
    )
    conn.execute(
        text(
            """
            INSERT INTO ingestion_jobs (id, data_source_id, status)
            VALUES (:id, :data_source_id, :status)
            """
        ),
        {"id": job_id, "data_source_id": data_source_id, "status": "completed"},
    )
    conn.execute(
        text(
            """
            INSERT INTO measurements_raw (
                id,
                job_id,
                data_source_id,
                row_index,
                column_name,
                value_raw,
                time_hours,
                value_numeric
            )
            VALUES (
                :id,
                :job_id,
                :data_source_id,
                :row_index,
                :column_name,
                :value_raw,
                :time_hours,
                :value_numeric
            )
            """
        ),
        {
            "id": raw_measurement_id,
            "job_id": job_id,
            "data_source_id": data_source_id,
            "row_index": 0,
            "column_name": "DO (%)",
            "value_raw": "100.0",
            "time_hours": 0.0,
            "value_numeric": 100.0,
        },
    )

    return {
        "measurement_type_id": str(measurement_type_id),
        "data_source_id": data_source_id,
        "job_id": job_id,
        "raw_measurement_id": raw_measurement_id,
    }


def _insert_normalized_measurement(
    conn: sa.Connection,
    deps: dict[str, str],
    quality: str,
    validation_flags=None,
) -> str:
    normalized_measurement_id = str(uuid4())
    conn.execute(
        text(
            """
            INSERT INTO measurements_normalized (
                id,
                raw_measurement_id,
                job_id,
                data_source_id,
                measurement_type_id,
                time_hours,
                value_numeric,
                quality,
                validation_flags
            )
            VALUES (
                :id,
                :raw_measurement_id,
                :job_id,
                :data_source_id,
                :measurement_type_id,
                :time_hours,
                :value_numeric,
                :quality,
                CAST(:validation_flags AS jsonb)
            )
            """
        ),
        {
            "id": normalized_measurement_id,
            "raw_measurement_id": deps["raw_measurement_id"],
            "job_id": deps["job_id"],
            "data_source_id": deps["data_source_id"],
            "measurement_type_id": deps["measurement_type_id"],
            "time_hours": 0.0,
            "value_numeric": 100.0,
            "quality": quality,
            "validation_flags": (
                json.dumps(validation_flags) if validation_flags is not None else None
            ),
        },
    )

    return normalized_measurement_id


def _insert_measurement(
    conn: sa.Connection,
    deps: dict[str, str],
    quality: str,
    normalized_measurement_id: str | None = None,
) -> str:
    measurement_id = str(uuid4())
    conn.execute(
        text(
            """
            INSERT INTO measurements (
                id,
                measurement_type_id,
                time_hours,
                value_numeric,
                quality,
                normalized_measurement_id
            )
            VALUES (
                :id,
                :measurement_type_id,
                :time_hours,
                :value_numeric,
                :quality,
                :normalized_measurement_id
            )
            """
        ),
        {
            "id": measurement_id,
            "measurement_type_id": deps["measurement_type_id"],
            "time_hours": 0.0,
            "value_numeric": 100.0,
            "quality": quality,
            "normalized_measurement_id": normalized_measurement_id,
        },
    )

    return measurement_id


def test_quality_constraints_accept_valid_values(requires_postgres):
    with _temporary_database() as database_url:
        _upgrade(database_url, "head")
        engine = sa.create_engine(database_url)

        with engine.begin() as conn:
            deps = _seed_measurement_dependencies(conn)
            for quality in ("good", "suspect", "bad"):
                norm_id = _insert_normalized_measurement(
                    conn, deps, quality,
                )
                _insert_measurement(
                    conn, deps, quality, norm_id,
                )

        # Verify all three values persisted
        with engine.connect() as conn:
            norm_count = conn.execute(
                text("SELECT count(*) FROM measurements_normalized")
            ).scalar_one()
            meas_count = conn.execute(
                text("SELECT count(*) FROM measurements")
            ).scalar_one()

        assert norm_count == 3
        assert meas_count == 3
        engine.dispose()


def test_quality_constraints_reject_invalid_values(requires_postgres):
    with _temporary_database() as database_url:
        _upgrade(database_url, "head")
        engine = sa.create_engine(database_url)

        with engine.begin() as conn:
            deps = _seed_measurement_dependencies(conn)
            normalized_measurement_id = _insert_normalized_measurement(conn, deps, "good")

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                _insert_normalized_measurement(conn, deps, "questionable")

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                _insert_measurement(conn, deps, "questionable", normalized_measurement_id)

        engine.dispose()


def test_validation_flags_constraints_accept_null_and_empty_array(requires_postgres):
    with _temporary_database() as database_url:
        _upgrade(database_url, "head")
        engine = sa.create_engine(database_url)

        with engine.begin() as conn:
            deps = _seed_measurement_dependencies(conn)
            empty_flags_id = _insert_normalized_measurement(conn, deps, "good", [])
            null_flags_id = _insert_normalized_measurement(conn, deps, "good", None)

        with engine.connect() as conn:
            empty_flags = conn.execute(
                text("SELECT validation_flags FROM measurements_normalized WHERE id = :id"),
                {"id": empty_flags_id},
            ).scalar_one()
            null_flags = conn.execute(
                text("SELECT validation_flags FROM measurements_normalized WHERE id = :id"),
                {"id": null_flags_id},
            ).scalar_one()

        assert empty_flags == []
        assert null_flags is None
        engine.dispose()


def test_validation_flags_constraints_reject_invalid_shape(requires_postgres):
    with _temporary_database() as database_url:
        _upgrade(database_url, "head")
        engine = sa.create_engine(database_url)

        with engine.begin() as conn:
            deps = _seed_measurement_dependencies(conn)

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                _insert_normalized_measurement(
                    conn,
                    deps,
                    "suspect",
                    [
                        {
                            "rule": "above_range",
                            "severity": "warning",
                            "message": "Bad severity",
                            "params": {},
                        }
                    ],
                )

        engine.dispose()


def test_quality_vocab_migration_backfills_existing_questionable_rows(requires_postgres):
    with _temporary_database() as database_url:
        _upgrade(database_url, QUALITY_VOCAB_DOWN_REVISION)
        engine = sa.create_engine(database_url)

        with engine.begin() as conn:
            deps = _seed_measurement_dependencies(conn)
            conn.execute(text(
                "ALTER TABLE measurements "
                "DROP CONSTRAINT IF EXISTS chk_measurements_quality"
            ))
            normalized_measurement_id = _insert_normalized_measurement(conn, deps, "questionable")
            measurement_id = _insert_measurement(
                conn,
                deps,
                "questionable",
                normalized_measurement_id,
            )

        _upgrade(database_url, QUALITY_VOCAB_REVISION)

        with engine.connect() as conn:
            measurement_quality = conn.execute(
                text("SELECT quality FROM measurements WHERE id = :id"),
                {"id": measurement_id},
            ).scalar_one()
            normalized_quality = conn.execute(
                text("SELECT quality FROM measurements_normalized WHERE id = :id"),
                {"id": normalized_measurement_id},
            ).scalar_one()

        assert measurement_quality == "suspect"
        assert normalized_quality == "suspect"
        engine.dispose()


def test_validation_flags_migration_backfills_legacy_rule_dicts(requires_postgres):
    with _temporary_database() as database_url:
        _upgrade(database_url, VALIDATION_FLAGS_DOWN_REVISION)
        engine = sa.create_engine(database_url)

        with engine.begin() as conn:
            deps = _seed_measurement_dependencies(conn)
            normalized_measurement_id = _insert_normalized_measurement(
                conn,
                deps,
                "suspect",
                {"above_range": {"value": 100.0, "max": 50.0}},
            )

        _upgrade(database_url, VALIDATION_FLAGS_REVISION)

        with engine.connect() as conn:
            validation_flags = conn.execute(
                text("SELECT validation_flags FROM measurements_normalized WHERE id = :id"),
                {"id": normalized_measurement_id},
            ).scalar_one()

        assert validation_flags == [
            {
                "rule": "above_range",
                "severity": "warn",
                "message": "Value exceeds the configured maximum",
                "params": {"value": 100.0, "max": 50.0},
            }
        ]
        engine.dispose()
