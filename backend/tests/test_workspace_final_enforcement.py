"""Acceptance coverage for final workspace ownership and analysis lineage."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.workspace_readiness import (
    REQUIRED_REVISION,
    WorkspaceReadinessError,
    _revision_contains_workspace_boundary,
    assert_workspace_schema_ready,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
FINAL_REVISION = REQUIRED_REVISION
DIRECT_OWNER_TABLES = (
    "analysis_runs",
    "curation_actions",
    "data_sources",
    "experiments",
    "measurements",
    "runs",
    "uploaded_files",
)


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


def _reject(engine, statement: str, parameters: dict[str, object]) -> None:
    with pytest.raises(IntegrityError) as exc_info:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters)

    assert exc_info.value.orig.sqlstate == "23514"


def test_runtime_readiness_accepts_descendant_revisions():
    assert _revision_contains_workspace_boundary("0010_enforce_workspace_ownership")
    assert _revision_contains_workspace_boundary("0012_corpus_load_ledger")
    assert _revision_contains_workspace_boundary("0013_ingestion_snapshot_repair")
    assert not _revision_contains_workspace_boundary("0009_workspace_audit_hashes")


def _seed_analysis_graph(engine) -> dict[str, object]:
    ids = {
        name: uuid4()
        for name in (
            "workspace_a",
            "workspace_b",
            "run_a",
            "run_b",
            "file_a",
            "file_b",
            "measurement_a",
            "measurement_b",
        )
    }
    with engine.begin() as connection:
        measurement_type_id = connection.execute(
            text("SELECT id FROM measurement_types ORDER BY code LIMIT 1")
        ).scalar_one()
        ids["measurement_type"] = measurement_type_id
        for suffix in ("a", "b"):
            connection.execute(
                text(
                    """
                    INSERT INTO workspaces (id, slug, name)
                    VALUES (:workspace_id, :slug, :name)
                    """
                ),
                {
                    "workspace_id": ids[f"workspace_{suffix}"],
                    "slug": f"final-{suffix}",
                    "name": f"Final {suffix.upper()}",
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO runs (id, workspace_id, name)
                    VALUES (:run_id, :workspace_id, :name)
                    """
                ),
                {
                    "run_id": ids[f"run_{suffix}"],
                    "workspace_id": ids[f"workspace_{suffix}"],
                    "name": f"Run {suffix.upper()}",
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO uploaded_files (
                        id, workspace_id, filename, file_size
                    )
                    VALUES (:file_id, :workspace_id, :filename, 1)
                    """
                ),
                {
                    "file_id": ids[f"file_{suffix}"],
                    "workspace_id": ids[f"workspace_{suffix}"],
                    "filename": f"{suffix}.csv",
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO measurements (
                        id, workspace_id, run_id, file_id,
                        measurement_type_id, time_hours, value_numeric
                    )
                    VALUES (
                        :measurement_id, :workspace_id, :run_id, :file_id,
                        :measurement_type_id, 0, 1
                    )
                    """
                ),
                {
                    "measurement_id": ids[f"measurement_{suffix}"],
                    "workspace_id": ids[f"workspace_{suffix}"],
                    "run_id": ids[f"run_{suffix}"],
                    "file_id": ids[f"file_{suffix}"],
                    "measurement_type_id": measurement_type_id,
                },
            )
    return ids


@pytest.mark.integration
def test_final_owner_columns_are_non_nullable(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        with engine.connect() as connection:
            nullable_by_table = dict(
                connection.execute(
                    text(
                        """
                        SELECT table_name, is_nullable
                        FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND column_name = 'workspace_id'
                          AND table_name = ANY(:table_names)
                        """
                    ),
                    {"table_names": list(DIRECT_OWNER_TABLES)},
                ).all()
            )

        assert nullable_by_table == {
            table_name: "NO" for table_name in DIRECT_OWNER_TABLES
        }
    finally:
        engine.dispose()


@pytest.mark.integration
def test_runtime_readiness_probes_the_application_database(guarded_database):
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    config = _alembic_config(db_url)
    try:
        with engine.connect() as connection:
            assert_workspace_schema_ready(connection)

        command.downgrade(config, "0009_workspace_audit_hashes")
        with engine.connect() as connection:
            with pytest.raises(WorkspaceReadinessError, match=FINAL_REVISION):
                assert_workspace_schema_ready(connection)
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    "drift_sql",
    (
        """
        DROP TRIGGER trg_audit_log_hash_chain ON public.audit_logs;
        CREATE TRIGGER trg_audit_log_hash_chain
        BEFORE INSERT ON public.workspaces
        FOR EACH ROW EXECUTE FUNCTION public.audit_log_hash_chain()
        """,
        """
        ALTER TABLE public.analysis_runs
        DISABLE TRIGGER trg_analysis_runs_input_workspace
        """,
        "DROP FUNCTION public.audit_log_compute_hash_v2",
        """
        DROP FUNCTION public.audit_log_compute_hash_v2(
            timestamp with time zone,
            character varying,
            character varying,
            character varying,
            character varying,
            jsonb,
            jsonb,
            character varying,
            character varying,
            character varying,
            uuid,
            character varying
        );
        CREATE FUNCTION public.audit_log_compute_hash_v2(integer)
        RETURNS integer
        LANGUAGE sql IMMUTABLE
        AS $$ SELECT $1 $$
        """,
    ),
)
def test_runtime_readiness_rejects_same_revision_schema_drift(
    guarded_database,
    drift_sql: str,
):
    engine = create_engine(guarded_database.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(drift_sql))
        with engine.connect() as connection:
            with pytest.raises(WorkspaceReadinessError, match="incomplete"):
                assert_workspace_schema_ready(connection)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_final_migration_refuses_unowned_rows(guarded_database):
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    config = _alembic_config(db_url)
    try:
        command.downgrade(config, "0009_workspace_audit_hashes")
        unowned_id = uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO uploaded_files (
                        id, workspace_id, filename, file_size
                    )
                    VALUES (:id, NULL, 'unowned.csv', 1)
                    """
                ),
                {"id": unowned_id},
            )

        with pytest.raises(
            RuntimeError,
            match=f"unowned uploaded_files row {unowned_id}",
        ):
            command.upgrade(config, FINAL_REVISION)

        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one() == "0009_workspace_audit_hashes"
    finally:
        engine.dispose()


@pytest.mark.integration
def test_final_migration_refuses_existing_cross_workspace_analysis_inputs(
    guarded_database,
):
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    config = _alembic_config(db_url)
    try:
        command.downgrade(config, "0009_workspace_audit_hashes")
        ids = _seed_analysis_graph(engine)
        invalid_id = uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO analysis_runs (
                        id, workspace_id, run_id, analysis_type,
                        method_version, input_measurement_ids
                    )
                    VALUES (
                        :id, :workspace_id, :run_id, 'growth', 'legacy-invalid',
                        jsonb_build_array(CAST(:measurement_id AS text))
                    )
                    """
                ),
                {
                    "id": invalid_id,
                    "workspace_id": ids["workspace_a"],
                    "run_id": ids["run_a"],
                    "measurement_id": ids["measurement_b"],
                },
            )

        with pytest.raises(
            RuntimeError,
            match=f"invalid analysis_runs lineage for row {invalid_id}",
        ):
            command.upgrade(config, FINAL_REVISION)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_final_migration_refuses_existing_cross_workspace_derived_inputs(
    guarded_database,
):
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    config = _alembic_config(db_url)
    try:
        command.downgrade(config, "0009_workspace_audit_hashes")
        ids = _seed_analysis_graph(engine)
        invalid_id = uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO derived_metrics (
                        id, run_id, result_type, method_version,
                        version, lineage_hash, input_measurement_ids
                    )
                    VALUES (
                        :id, :run_id, 'yield', 'legacy-invalid',
                        1, 'legacy-invalid',
                        jsonb_build_array(CAST(:measurement_id AS text))
                    )
                    """
                ),
                {
                    "id": invalid_id,
                    "run_id": ids["run_a"],
                    "measurement_id": ids["measurement_b"],
                },
            )

        with pytest.raises(
            RuntimeError,
            match=f"invalid derived_metrics lineage for row {invalid_id}",
        ):
            command.upgrade(config, FINAL_REVISION)
    finally:
        engine.dispose()


@pytest.mark.acceptance
@pytest.mark.integration
def test_analysis_inputs_and_materialization_stay_in_workspace(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_analysis_graph(engine)
    valid_analysis_id = uuid4()
    valid_derived_id = uuid4()
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO analysis_runs (
                        id, workspace_id, run_id, uploaded_file_id,
                        analysis_type, method_version, input_query,
                        input_measurement_ids
                    )
                    VALUES (
                        :analysis_id, :workspace_id, :run_id, :file_id,
                        'growth', 'v1',
                        jsonb_build_object(
                            'run_id', CAST(:run_id AS text),
                            'file_id', CAST(:file_id AS text)
                        ),
                        jsonb_build_array(CAST(:measurement_id AS text))
                    )
                    """
                ),
                {
                    "analysis_id": valid_analysis_id,
                    "workspace_id": ids["workspace_a"],
                    "run_id": ids["run_a"],
                    "file_id": ids["file_a"],
                    "measurement_id": ids["measurement_a"],
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO derived_metrics (
                        id, run_id, analysis_run_id, result_type,
                        method_version, version, lineage_hash,
                        input_measurement_ids
                    )
                    VALUES (
                        :derived_id, :run_id, :analysis_id, 'growth_rate',
                        'v1', 1, 'valid-lineage',
                        jsonb_build_array(CAST(:measurement_id AS text))
                    )
                    """
                ),
                {
                    "derived_id": valid_derived_id,
                    "run_id": ids["run_a"],
                    "analysis_id": valid_analysis_id,
                    "measurement_id": ids["measurement_a"],
                },
            )

        _reject(
            engine,
            """
            INSERT INTO analysis_runs (
                workspace_id, run_id, uploaded_file_id,
                analysis_type, method_version, input_measurement_ids
            )
            VALUES (
                :workspace_id, :run_id, :file_id, 'growth', 'cross-workspace',
                jsonb_build_array(CAST(:measurement_id AS text))
            )
            """,
            {
                "workspace_id": ids["workspace_a"],
                "run_id": ids["run_a"],
                "file_id": ids["file_a"],
                "measurement_id": ids["measurement_b"],
            },
        )
        _reject(
            engine,
            """
            INSERT INTO derived_metrics (
                run_id, result_type, method_version, version,
                lineage_hash, input_measurement_ids
            )
            VALUES (
                :run_id, 'yield', 'cross-workspace', 1,
                'invalid-lineage',
                jsonb_build_array(CAST(:measurement_id AS text))
            )
            """,
            {
                "run_id": ids["run_a"],
                "measurement_id": ids["measurement_b"],
            },
        )

        with engine.connect() as connection:
            persisted = connection.execute(
                text(
                    """
                    SELECT ar.workspace_id, dm.run_id
                    FROM analysis_runs AS ar
                    JOIN derived_metrics AS dm
                      ON dm.analysis_run_id = ar.id
                    WHERE ar.id = :analysis_id
                      AND dm.id = :derived_id
                    """
                ),
                {
                    "analysis_id": valid_analysis_id,
                    "derived_id": valid_derived_id,
                },
            ).one()
            invalid_rows = connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM analysis_runs
                    WHERE method_version = 'cross-workspace'
                    """
                )
            ).scalar_one()

        assert persisted == (ids["workspace_a"], ids["run_a"])
        assert invalid_rows == 0
    finally:
        engine.dispose()
