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

from app.core.quality import classify_reading, missing_reading_sql

BACKEND_ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration
LEGACY_QUARANTINE_ID = "00000000-0000-4000-8000-000000000099"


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
        text(
            """
            INSERT INTO experiments (id, workspace_id, name)
            VALUES (:id, :workspace_id, :name)
            """
        ),
        {
            "id": experiment_id,
            "workspace_id": LEGACY_QUARANTINE_ID,
            "name": "quality contract test",
        },
    )
    conn.execute(
        text(
            """
            INSERT INTO runs (id, workspace_id, experiment_id, name)
            VALUES (:id, :workspace_id, :experiment_id, :name)
            """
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
            """
            INSERT INTO data_sources (
                id, workspace_id, run_id, source_type, source_name, checksum
            )
            VALUES (
                :id, :workspace_id, :run_id, :source_type, :source_name, :checksum
            )
            """
        ),
        {
            "id": data_source_id,
            "workspace_id": LEGACY_QUARANTINE_ID,
            "run_id": run_id,
            "source_type": "csv_upload",
            "source_name": "quality.csv",
            "checksum": uuid4().hex,
        },
    )
    conn.execute(
        text(
            """
            INSERT INTO ingestion_jobs (id, data_source_id, status, completed_at)
            VALUES (:id, :data_source_id, :status, CURRENT_TIMESTAMP)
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
        "run_id": run_id,
        "workspace_id": LEGACY_QUARANTINE_ID,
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
                workspace_id,
                run_id,
                measurement_type_id,
                time_hours,
                value_numeric,
                quality,
                normalized_measurement_id
            )
            VALUES (
                :id,
                :workspace_id,
                :run_id,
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
            "workspace_id": deps["workspace_id"],
            "run_id": deps["run_id"],
            "measurement_type_id": deps["measurement_type_id"],
            "time_hours": 0.0,
            "value_numeric": 100.0,
            "quality": quality,
            "normalized_measurement_id": normalized_measurement_id,
        },
    )

    return measurement_id


def test_missing_reading_sql_agrees_with_classify_reading(guarded_database):
    readings = [None, float("nan"), float("inf"), float("-inf"), 0.0, 12.5]
    rows = sa.values(
        sa.column("position", sa.Integer), sa.column("reading", sa.Float), name="readings"
    ).data(list(enumerate(readings)))
    engine = sa.create_engine(guarded_database.database_url)
    try:
        with engine.connect() as conn:
            sql_missing = conn.execute(
                sa.select(rows.c.position)
                .where(missing_reading_sql(rows.c.reading))
                .order_by(rows.c.position)
            ).scalars().all()
            sql_present = conn.execute(
                sa.select(rows.c.position)
                .where(~missing_reading_sql(rows.c.reading))
                .order_by(rows.c.position)
            ).scalars().all()
    finally:
        engine.dispose()

    python_missing = [i for i, value in enumerate(readings) if classify_reading(value) == "missing"]
    assert sql_missing == [0, 1]
    assert python_missing == [0, 1]
    assert sql_present == [2, 3, 4, 5]


def test_quality_constraints_accept_valid_values(guarded_database):
    database_url = guarded_database.migration_database_url
    _upgrade(database_url, "head")
    engine = sa.create_engine(database_url)

    with engine.begin() as conn:
        for quality in ("good", "suspect", "bad"):
            deps = _seed_measurement_dependencies(conn)
            norm_id = _insert_normalized_measurement(
                conn,
                deps,
                quality,
            )
            _insert_measurement(
                conn,
                deps,
                quality,
                norm_id,
            )

    with engine.connect() as conn:
        norm_count = conn.execute(
            text("SELECT count(*) FROM measurements_normalized")
        ).scalar_one()
        meas_count = conn.execute(text("SELECT count(*) FROM measurements")).scalar_one()

    assert norm_count == 3
    assert meas_count == 3
    engine.dispose()


def test_quality_constraints_reject_invalid_values(guarded_database):
    database_url = guarded_database.migration_database_url
    _upgrade(database_url, "head")
    engine = sa.create_engine(database_url)

    with engine.begin() as conn:
        deps = _seed_measurement_dependencies(conn)
        invalid_norm_deps = _seed_measurement_dependencies(conn)
        normalized_measurement_id = _insert_normalized_measurement(conn, deps, "good")

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_normalized_measurement(conn, invalid_norm_deps, "questionable")

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_measurement(conn, deps, "questionable", normalized_measurement_id)

    engine.dispose()


def test_validation_flags_constraints_accept_null_and_empty_array(guarded_database):
    database_url = guarded_database.migration_database_url
    _upgrade(database_url, "head")
    engine = sa.create_engine(database_url)

    with engine.begin() as conn:
        empty_flags_deps = _seed_measurement_dependencies(conn)
        null_flags_deps = _seed_measurement_dependencies(conn)
        empty_flags_id = _insert_normalized_measurement(
            conn, empty_flags_deps, "good", []
        )
        null_flags_id = _insert_normalized_measurement(
            conn, null_flags_deps, "good", None
        )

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


def test_validation_flags_constraints_reject_invalid_shape(guarded_database):
    database_url = guarded_database.migration_database_url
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


def test_quality_vocab_baseline_rejects_legacy_questionable_rows(guarded_database):
    database_url = guarded_database.migration_database_url
    _upgrade(database_url, "head")
    engine = sa.create_engine(database_url)

    with engine.begin() as conn:
        deps = _seed_measurement_dependencies(conn)

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_normalized_measurement(conn, deps, "questionable")

    engine.dispose()


def test_validation_flags_baseline_rejects_legacy_rule_dicts(guarded_database):
    database_url = guarded_database.migration_database_url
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
                {"above_range": {"value": 100.0, "max": 50.0}},
            )

    engine.dispose()
