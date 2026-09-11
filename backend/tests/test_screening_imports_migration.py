"""Revision screening_imports_20260906_01 preserves every row it upgrades past."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "delegated_tokens_20260906_01"
SCREENING_REVISION = "screening_imports_20260906_01"

WORKSPACE = "00000000-0000-4000-8000-000000000099"
RUN = "68900000-0000-4000-8000-0000000000c1"


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def _prepared_target(guarded_database, suffix: str):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_{suffix}"
    )
    reset_test_database(target)
    previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
    assert previous.returncode == 0, previous.stderr
    return target


def _seed(connection) -> dict[str, str]:
    source_id, sample_id, acquisition_id = str(uuid4()), str(uuid4()), str(uuid4())
    connection.execute(
        text(
            "INSERT INTO runs (id, workspace_id, name, status)"
            " VALUES (:id, :workspace_id, 'pre-screening run', 'completed')"
        ),
        {"id": RUN, "workspace_id": WORKSPACE},
    )
    connection.execute(
        text(
            "INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_kind)"
            " VALUES (:id, :workspace_id, :run_id, 'csv_upload', 'assay')"
        ),
        {"id": source_id, "workspace_id": WORKSPACE, "run_id": RUN},
    )
    connection.execute(
        text(
            "INSERT INTO acquisitions"
            " (id, workspace_id, run_id, source_kind, native_origin, identity_status,"
            "  technical_replicate_label)"
            " VALUES (:id, :workspace_id, :run_id, 'assay',"
            " '{\"schema_version\": 1, \"kind\": \"sample_collection\"}'::jsonb,"
            " 'recorded', NULL)"
        ),
        {"id": acquisition_id, "workspace_id": WORKSPACE, "run_id": RUN},
    )
    connection.execute(
        text(
            "INSERT INTO samples (id, run_id, sample_code, time_source)"
            " VALUES (:id, :run_id, 'S-pre', 'manual')"
        ),
        {"id": sample_id, "run_id": RUN},
    )
    return {"source": source_id, "sample": sample_id, "acquisition": acquisition_id}


@pytest.mark.integration
def test_a_populated_upgrade_preserves_rows_and_declares_nothing_it_cannot_know(
    guarded_database,
):
    target = _prepared_target(guarded_database, "screening_upgrade")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            seeded = _seed(connection)

        upgrade = _alembic(target, "upgrade", SCREENING_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr

        with engine.begin() as connection:
            run = connection.execute(
                text("SELECT execution_kind FROM runs WHERE id = :id"), {"id": RUN}
            ).mappings().one()
            acquisition = connection.execute(
                text("SELECT placement, technical_replicate_label FROM acquisitions"
                     " WHERE id = :id"),
                {"id": seeded["acquisition"]},
            ).mappings().one()
            samples = connection.execute(
                text("SELECT count(*) FROM samples WHERE run_id = :run"), {"run": RUN}
            ).scalar_one()
            batches = connection.execute(
                text("SELECT count(*) FROM screening_import_batches")
            ).scalar_one()
        assert run["execution_kind"] == "unknown"
        assert acquisition["placement"] is None
        assert samples == 1
        assert batches == 0
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT to_regclass('idx_screening_items_batch_row')"
            )).scalar_one() is None
    finally:
        engine.dispose()


@pytest.mark.integration
def test_the_upgraded_schema_binds_a_placement_to_its_replicate_label(guarded_database):
    target = _prepared_target(guarded_database, "screening_upgrade_guards")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            seeded = _seed(connection)
        assert _alembic(target, "upgrade", SCREENING_REVISION).returncode == 0

        with engine.connect() as connection:
            with pytest.raises(DBAPIError) as refused:
                connection.execute(
                    text(
                        "INSERT INTO acquisitions"
                        " (id, workspace_id, run_id, source_kind, native_origin,"
                        "  identity_status, placement)"
                        " VALUES (:id, :workspace_id, :run_id, 'assay',"
                        " '{\"schema_version\": 1, \"kind\": \"sample_collection\"}'::jsonb,"
                        " 'recorded',"
                        " '{\"schema_version\": 1, \"kind\": \"assay_well\","
                        "   \"plate_key\": \"P1\", \"well\": \"A01\"}'::jsonb)"
                    ),
                    {"id": str(uuid4()), "workspace_id": WORKSPACE, "run_id": RUN},
                )
            assert refused.value.orig.sqlstate == "23514"
            connection.rollback()

        with engine.connect() as connection:
            with pytest.raises(DBAPIError) as refused:
                connection.execute(
                    text(
                        "INSERT INTO acquisitions"
                        " (id, workspace_id, run_id, source_kind, native_origin,"
                        "  identity_status, technical_replicate_label, placement)"
                        " VALUES (:id, :workspace_id, :run_id, 'assay',"
                        " '{\"schema_version\": 1, \"kind\": \"sample_collection\"}'::jsonb,"
                        " 'recorded', 'r1',"
                        " '{\"schema_version\": 1, \"kind\": \"culture_well\","
                        "   \"plate_key\": \"P1\", \"well\": \"A01\"}'::jsonb)"
                    ),
                    {"id": str(uuid4()), "workspace_id": WORKSPACE, "run_id": RUN},
                )
            assert refused.value.orig.sqlstate == "23514"
            connection.rollback()

        with engine.connect() as connection:
            with pytest.raises(DBAPIError) as refused:
                for _ in range(2):
                    connection.execute(
                        text(
                            "INSERT INTO acquisitions"
                            " (id, workspace_id, run_id, source_kind, native_origin,"
                            "  identity_status, placement)"
                            " VALUES (:id, :workspace_id, :run_id, 'assay',"
                            " '{\"schema_version\": 1, \"kind\": \"sample_collection\"}'::jsonb,"
                            " 'recorded',"
                            " '{\"schema_version\": 1, \"kind\": \"culture_well\","
                            "   \"plate_key\": \"P1\", \"well\": \"A01\"}'::jsonb)"
                        ),
                        {"id": str(uuid4()), "workspace_id": WORKSPACE, "run_id": RUN},
                    )
            assert refused.value.orig.sqlstate == "23505"
            connection.rollback()

        with engine.connect() as connection:
            with pytest.raises(DBAPIError) as refused:
                for _ in range(2):
                    connection.execute(
                        text(
                            "INSERT INTO acquisitions"
                            " (id, workspace_id, run_id, source_kind, native_origin,"
                            "  identity_status, technical_replicate_label, placement)"
                            " VALUES (:id, :workspace_id, :run_id, 'assay',"
                            " '{\"schema_version\": 1, \"kind\": \"sample_collection\"}'::jsonb,"
                            " 'recorded', 'r1',"
                            " '{\"schema_version\": 1, \"kind\": \"assay_well\","
                            "   \"plate_key\": \"P1\", \"well\": \"A01\"}'::jsonb)"
                        ),
                        {"id": str(uuid4()), "workspace_id": WORKSPACE, "run_id": RUN},
                    )
            assert refused.value.orig.sqlstate == "23505"
            connection.rollback()

        with engine.connect() as connection:
            with pytest.raises(DBAPIError) as refused:
                connection.execute(
                    text(
                        "UPDATE acquisitions SET placement ="
                        " '{\"schema_version\": 1, \"kind\": \"culture_well\","
                        "   \"plate_key\": \"P1\", \"well\": \"B02\"}'::jsonb"
                        " WHERE id = :id"
                    ),
                    {"id": seeded["acquisition"]},
                )
            assert refused.value.orig.sqlstate == "23514"
            connection.rollback()
        with engine.connect() as connection:
            rows = connection.execute(text(
                "SELECT id, placement, technical_replicate_label FROM acquisitions WHERE run_id = :run"
            ), {"run": RUN}).all()
        assert rows == [(UUID(seeded["acquisition"]), None, None)]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_screening_downgrade_preserves_admission_audit(guarded_database):
    target = _prepared_target(guarded_database, "screening_down")
    engine = create_engine(target.migration_database_url)
    try:
        up = _alembic(target, "upgrade", SCREENING_REVISION)
        assert up.returncode == 0, up.stderr
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO audit_logs (action, target_type, target_id, actor)"
                " VALUES ('create', 'screening_import', 'screening-downgrade', 'worker')"
            ))
        down = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert down.returncode == 0, down.stderr
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT count(*) FROM audit_logs WHERE target_id = 'screening-downgrade'"
            )).scalar_one() == 1
        with pytest.raises(DBAPIError) as refused, engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO audit_logs (action, target_type, target_id, actor)"
                " VALUES ('create', 'screening_import', 'new-after-downgrade', 'worker')"
            ))
        assert refused.value.orig.sqlstate == "23514"
        assert refused.value.orig.diag.constraint_name == "audit_logs_target_type_check"
        up = _alembic(target, "upgrade", SCREENING_REVISION)
        assert up.returncode == 0, up.stderr
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("placement", ["{}", '{"schema_version": 1, "kind": "culture_well", "plate_key": 123, "well": "A01"}'])
def test_screening_placement_requires_complete_typed_keys(guarded_database, placement):
    target = _prepared_target(guarded_database, "screening_placement")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            _seed(connection)
        up = _alembic(target, "upgrade", SCREENING_REVISION)
        assert up.returncode == 0, up.stderr
        with pytest.raises(DBAPIError) as refused, engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO acquisitions (workspace_id, run_id, source_kind, native_origin, identity_status, placement)"
                " VALUES (:workspace, :run, 'assay',"
                " '{\"schema_version\": 1, \"kind\": \"sample_collection\"}'::jsonb,"
                " 'recorded', CAST(:placement AS jsonb))"
            ), {"workspace": WORKSPACE, "run": RUN, "placement": placement})
        assert refused.value.orig.sqlstate == "23514"
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT count(*) FROM acquisitions WHERE run_id = :run"
            ), {"run": RUN}).scalar_one() == 1
    finally:
        engine.dispose()
