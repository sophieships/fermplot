"""A plain upload commits its rows, audit and receipt as one scoped command."""

from time import monotonic

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
import pytest

from app.api.endpoints import upload
from app.core.capabilities import configured_capabilities
from app.models.domain import AuditLog, CommandReceipt

from tests.planning_fixtures import planning as planning
from tests.upload_fixtures import (
    QUEUE_MODELS,
    _finish_job,
    _new_run,
    _plain_upload,
    _receipts,
    _reservation_states,
    _row_counts,
    _stored_files,
    _upload_capacity,
    uploads as uploads,
)

pytestmark = pytest.mark.integration


def _committed(engine):
    with Session(engine) as db:
        return (
            _row_counts(engine, QUEUE_MODELS + (CommandReceipt,)),
            db.query(AuditLog).count(),
        )


def test_upload_commits_one_receipt_with_its_rows(uploads, monkeypatch):
    client, engine, _ = uploads
    run_id = _new_run(engine)

    queued = _plain_upload(client, run_id=run_id)
    assert queued.status_code == 202, queued.text
    queued_job = queued.json()["job_id"]
    assert _receipts(engine) == [(202, "ingestion_job", queued_job)]

    active = _plain_upload(client, run_id=run_id)
    assert active.status_code == 202, active.text
    _finish_job(engine, queued_job)
    completed = _plain_upload(client, run_id=run_id)
    assert completed.status_code == 200, completed.text
    forced = _plain_upload(client, run_id=run_id, force_reprocess=True)
    assert forced.status_code == 202, forced.text
    assert forced.json()["job_id"] != queued_job

    assert _receipts(engine) == sorted(
        [
            (202, "ingestion_job", queued_job),
            (202, "ingestion_job", queued_job),
            (200, "data_source", completed.json()["data_source_id"]),
            (202, "ingestion_job", forced.json()["job_id"]),
        ]
    )
    before = _receipts(engine)
    with monkeypatch.context() as ceiling:
        ceiling.setattr(upload, "MAX_FILE_SIZE", 8)
        assert _plain_upload(client).status_code == 413
    assert _plain_upload(client, run_id="not-a-run").status_code == 404
    assert _receipts(engine) == before


def test_upload_budget_expiry_at_commit_rolls_back_everything(uploads, monkeypatch, tmp_path):
    client, engine, _ = uploads
    _upload_capacity(engine, tmp_path)
    before = _committed(engine)
    spent = 0.0

    def budget_clock():
        return monotonic() + spent

    def spend_the_budget(session):
        nonlocal spent
        if not session.in_nested_transaction() and session.query(CommandReceipt).count() > 0:
            spent = 3600.0

    monkeypatch.setattr("app.db.transaction_budget.monotonic", budget_clock)
    event.listen(Session, "before_commit", spend_the_budget)
    try:
        refused = _plain_upload(client)
    finally:
        event.remove(Session, "before_commit", spend_the_budget)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "command_busy"
    assert _committed(engine) == before
    assert _stored_files(tmp_path) == []
    assert _reservation_states(engine) == ["abandoned"]


def test_upload_audit_failure_rolls_back_in_a_non_strict_environment(
    uploads, guarded_database, monkeypatch, tmp_path
):
    client, engine, _ = uploads
    monkeypatch.setenv("AUDIT_STRICT", "false")
    before = _committed(engine)
    owner = create_engine(guarded_database.migration_database_url)
    with owner.begin() as connection:
        connection.execute(
            text("""
            CREATE FUNCTION reject_upload_audit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'forced audit failure'; END $$;
            CREATE TRIGGER reject_upload_audit BEFORE INSERT ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION reject_upload_audit();
        """)
        )
    try:
        refused = _plain_upload(client)
    finally:
        with owner.begin() as connection:
            connection.execute(
                text(
                    "DROP TRIGGER reject_upload_audit ON audit_logs; "
                    "DROP FUNCTION reject_upload_audit()"
                )
            )
        owner.dispose()

    assert refused.status_code == 500, refused.text
    assert _committed(engine) == before
    assert _stored_files(tmp_path) == []


def test_plain_upload_needs_no_capability(uploads, monkeypatch):
    client, engine, _ = uploads
    for name in configured_capabilities():
        monkeypatch.setenv(f"FEATURE_{name.upper()}_ENABLED", "false")

    response = _plain_upload(client)

    assert response.status_code == 202, response.text
    assert _receipts(engine) == [(202, "ingestion_job", response.json()["job_id"])]


@pytest.mark.scale
def test_upload_at_the_size_ceiling_commits_within_the_default_budget(uploads):
    client, engine, _ = uploads
    row = b"%d,0.123456\n"
    lines = [b"Time (h),OD 600\n"]
    size = len(lines[0])
    while size < upload.MAX_FILE_SIZE:
        lines.append(row % len(lines))
        size += len(lines[-1])
    content = b"".join(lines)[: upload.MAX_FILE_SIZE]

    response = _plain_upload(client, content=content, filename="ceiling.csv")

    assert response.status_code == 202, response.text
    assert _receipts(engine) == [(202, "ingestion_job", response.json()["job_id"])]
