"""Revision ingest_status_guard_20261107_01 keeps every stored status and refuses undeclared moves."""

import pytest
from sqlalchemy import create_engine, text

from app.core.ingestion_status import IngestionJobStatus, UploadedFileStatus
from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "mapping_unit_check_20261107_01"
REVISION = "ingest_status_guard_20261107_01"


def _seed(connection):
    workspace_id = connection.execute(
        text("INSERT INTO workspaces (slug, name) VALUES ('guard', 'Guard') RETURNING id")
    ).scalar_one()
    run_id = connection.execute(
        text(
            "INSERT INTO runs (workspace_id, name, status) "
            "VALUES (:workspace, 'guard', 'draft') RETURNING id"
        ),
        {"workspace": workspace_id},
    ).scalar_one()
    uploads = {
        status: connection.execute(
            text(
                "INSERT INTO uploaded_files (workspace_id, filename, file_size, status) "
                "VALUES (:workspace, 'guard.csv', 1, :status) RETURNING id"
            ),
            {"workspace": workspace_id, "status": status},
        ).scalar_one()
        for status in UploadedFileStatus
    }
    jobs = {}
    for status in IngestionJobStatus:
        source_id = connection.execute(
            text(
                "INSERT INTO data_sources (workspace_id, run_id, source_type) "
                "VALUES (:workspace, :run, 'csv') RETURNING id"
            ),
            {"workspace": workspace_id, "run": run_id},
        ).scalar_one()
        jobs[status] = connection.execute(
            text(
                "INSERT INTO ingestion_jobs (data_source_id, status, completed_at) "
                "VALUES (:source, :status, now()) RETURNING id"
            ),
            {"source": source_id, "status": status},
        ).scalar_one()
    return jobs, uploads


def _statuses(engine, table):
    with engine.connect() as connection:
        return {
            row.id: row.status
            for row in connection.execute(text(f"SELECT id, status FROM {table}"))
        }


def test_stored_statuses_survive_and_only_the_upgrade_refuses_an_undeclared_move(guarded_database):
    target = prepared_target(guarded_database, "ingest_status_guard", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    reopen = "UPDATE uploaded_files SET status = 'processing' WHERE id = :id"
    revive = "UPDATE ingestion_jobs SET status = 'pending' WHERE id = :id"
    try:
        with engine.begin() as connection:
            jobs, uploads = _seed(connection)

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        assert _statuses(engine, "ingestion_jobs") == {job: status for status, job in jobs.items()}
        assert _statuses(engine, "uploaded_files") == {
            upload: status for status, upload in uploads.items()
        }
        assert _refused(engine, reopen, {"id": uploads["completed"]})[0] == "23514"
        assert _refused(engine, revive, {"id": jobs["superseded"]})[0] == "23514"

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.begin() as connection:
            connection.execute(text(reopen), {"id": uploads["completed"]})
            connection.execute(text(revive), {"id": jobs["superseded"]})
        assert _statuses(engine, "uploaded_files")[uploads["completed"]] == "processing"
    finally:
        engine.dispose()
