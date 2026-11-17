"""Acceptance coverage for final workspace ownership."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.workspace_readiness import (
    REQUIRED_REVISION,
    WorkspaceReadinessError,
    assert_workspace_schema_ready,
)

pytestmark = pytest.mark.core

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


def _reject(engine, statement: str, parameters: dict[str, object]) -> None:
    with pytest.raises(IntegrityError) as exc_info:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters)

    assert exc_info.value.orig.sqlstate == "23514"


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
def test_workspace_status_vocabulary_is_database_constrained(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    insert = """
        INSERT INTO workspaces (id, slug, name, status)
        VALUES (:workspace_id, :slug, :name, :status)
    """
    try:
        for status in ("active", "archived", "quarantined"):
            with engine.begin() as connection:
                connection.execute(
                    text(insert),
                    {
                        "workspace_id": uuid4(),
                        "slug": f"status-{status}",
                        "name": f"Status {status}",
                        "status": status,
                    },
                )

        _reject(
            engine,
            insert,
            {
                "workspace_id": uuid4(),
                "slug": "status-retired",
                "name": "Status retired",
                "status": "retired",
            },
        )
    finally:
        engine.dispose()


@pytest.mark.integration
def test_runtime_readiness_probes_the_application_database(guarded_database):
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    try:
        with engine.connect() as connection:
            assert_workspace_schema_ready(connection)

        with engine.begin() as connection:
            connection.execute(
                text("UPDATE alembic_version SET version_num = 'stale_pre_user_revision'")
            )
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
        ALTER TABLE public.analysis_runs
        ALTER COLUMN workspace_id DROP NOT NULL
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
