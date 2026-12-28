"""A plain upload commits its rows, audit and receipt as one scoped command."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from app.api import upload_commands
from app.auth import configured_capabilities
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.kernel.wire import RECEIPT_ID_HEADER
from app.models.domain import AuditLog, CommandReceipt
from app.services import upload_storage
from app.services.command_receipts import advisory_lock_key
from tests.database_synchronization import wait_for_advisory_lock_waiter
from tests.planning_fixtures import planning as planning
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    PLAIN_CSV,
    QUEUE_MODELS,
    _finish_job,
    _new_run,
    _plain_upload,
    _receipts,
    _reservation_states,
    _row_counts,
    _stored_files,
    _upload_capacity,
)
from tests.upload_fixtures import (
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
            (202, "duplicate_ingestion_job", queued_job),
            (200, "data_source", completed.json()["data_source_id"]),
            (202, "duplicate_ingestion_job", forced.json()["job_id"]),
        ]
    )
    before = _receipts(engine)
    with monkeypatch.context() as ceiling:
        ceiling.setattr(upload_storage, "MAX_FILE_SIZE", 8)
        assert _plain_upload(client).status_code == 413
    assert _plain_upload(client, run_id="not-a-run").status_code == 404
    assert _receipts(engine) == before


def test_a_forced_duplicate_audits_the_reprocess_it_queues(uploads):
    client, engine, actor = uploads
    run_id = _new_run(engine)
    first = _plain_upload(client, run_id=run_id)
    _finish_job(engine, first.json()["job_id"])

    forced = _plain_upload(client, run_id=run_id, force_reprocess=True)
    assert forced.status_code == 202, forced.text
    while_active = _plain_upload(client, run_id=run_id, force_reprocess=True)
    assert while_active.json()["job_id"] == forced.json()["job_id"]

    with Session(engine) as db:
        rows = db.query(AuditLog).filter_by(target_type="ingestion_job").all()
    assert [
        (row.action, row.target_id, row.after_json, row.workspace_id, row.principal_id)
        for row in rows
    ] == [
        (
            "create",
            forced.json()["job_id"],
            {
                "data_source_id": forced.json()["data_source_id"],
                "kind": "reprocess",
                "status": "pending",
            },
            DEVELOPMENT_SANDBOX_ID,
            actor.id,
        )
    ]
    assert str(rows[0].receipt_id) == forced.headers[RECEIPT_ID_HEADER]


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
    monkeypatch.setenv("ENV", "development")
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
    while size < upload_storage.MAX_FILE_SIZE:
        lines.append(row % len(lines))
        size += len(lines[-1])
    content = b"".join(lines)[: upload_storage.MAX_FILE_SIZE]

    response = _plain_upload(client, content=content, filename="ceiling.csv")

    assert response.status_code == 202, response.text
    assert _receipts(engine) == [(202, "ingestion_job", response.json()["job_id"])]


@pytest.mark.parametrize(
    ("headers", "detail"),
    [
        (
            {},
            {
                "code": "idempotency_key_required",
                "message": "Send an Idempotency-Key header with this request.",
            },
        ),
        (
            {"Idempotency-Key": "short"},
            {
                "code": "idempotency_key_invalid",
                "message": "The Idempotency-Key header has an invalid format.",
            },
        ),
    ],
)
def test_upload_without_a_valid_key_writes_nothing(uploads, tmp_path, headers, detail):
    client, engine, _ = uploads
    before = _committed(engine)

    refused = _plain_upload(client, headers=headers)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == detail
    assert _committed(engine) == before
    assert _stored_files(tmp_path) == []
    assert _reservation_states(engine) == []


def _replays(client, engine, tmp_path, headers, **data):
    first = _plain_upload(client, headers=headers, **data)
    committed, files = _committed(engine), _stored_files(tmp_path)

    again = _plain_upload(client, headers=headers, **data)

    assert again.status_code == first.status_code, again.text
    assert "Command-Replayed" not in first.headers
    assert again.headers["Command-Replayed"] == "true"
    assert again.headers["Command-Receipt-ID"] == first.headers["Command-Receipt-ID"]
    assert again.json() == first.json()
    assert (_committed(engine), _stored_files(tmp_path)) == (committed, files)
    return first


def test_a_repeated_upload_replays_its_receipt(uploads, tmp_path):
    client, engine, _ = uploads

    first = _replays(client, engine, tmp_path, keyed({}))

    assert first.status_code == 202, first.text
    assert _receipts(engine) == [(202, "ingestion_job", first.json()["job_id"])]
    assert _row_counts(engine)["DataSource"] == _row_counts(engine)["IngestionJob"] == 1


def test_a_repeated_duplicate_replays_the_reused_source(uploads, tmp_path):
    client, engine, _ = uploads
    run_id = _new_run(engine)
    _finish_job(engine, _plain_upload(client, run_id=run_id).json()["job_id"])

    duplicate = _replays(client, engine, tmp_path, keyed({}), run_id=run_id)

    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["is_duplicate"] is True


def test_the_same_key_with_another_request_is_refused(uploads, tmp_path):
    client, engine, _ = uploads
    headers = keyed({})
    assert _plain_upload(client, headers=headers).status_code == 202
    committed, files = _committed(engine), _stored_files(tmp_path)

    for changed in ({"content": PLAIN_CSV + b"2,0.3\n"}, {"timezone": "Europe/Paris"}):
        refused = _plain_upload(client, headers=headers, **changed)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "idempotency_key_mismatch"

    assert (_committed(engine), _stored_files(tmp_path)) == (committed, files)


def test_a_concurrent_repeat_waits_and_replays_the_original(uploads, monkeypatch, tmp_path):
    client, engine, actor = uploads
    headers = keyed({})
    lock = advisory_lock_key(
        DEVELOPMENT_SANDBOX_ID, actor.id, "uploads.create", headers["Idempotency-Key"]
    )
    inside = Event()
    original = upload_commands.create_run_and_datasource

    def hold_until_the_repeat_waits(*args, **kwargs):
        inside.set()
        with Session(engine) as observer:
            wait_for_advisory_lock_waiter(observer, lock)
        return original(*args, **kwargs)

    monkeypatch.setattr(upload_commands, "create_run_and_datasource", hold_until_the_repeat_waits)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending_first = pool.submit(_plain_upload, client, headers=headers)
        assert inside.wait(10)
        repeat = pool.submit(_plain_upload, client, headers=headers).result()
        first = pending_first.result()

    assert (first.status_code, repeat.status_code) == (202, 202), repeat.text
    assert repeat.headers["Command-Replayed"] == "true"
    assert repeat.json() == first.json()
    assert len(_receipts(engine)) == 1
    assert _row_counts(engine)["DataSource"] == _row_counts(engine)["IngestionJob"] == 1
