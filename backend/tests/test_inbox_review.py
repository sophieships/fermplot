"""Workspace boundaries for watched exports and their promoted versions."""

from uuid import uuid4

import pytest
from limits import parse
from sqlalchemy.orm import Session

from app.core.rate_limit import STAGE_LIMIT, limiter
from app.models.domain import AuditLog
from tests.delegated_fixtures import FIRST_RUN, HUMAN, _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.migration_fixtures import _alembic
from tests.source_change_fixtures import _confirm, _review
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import PLAIN_CSV, _ingest, _plain_upload, _stage

pytestmark = pytest.mark.integration


@pytest.fixture
def inbox(delegated, tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    client, engine = delegated
    secret, minted = _mint(client, scopes=["files:stage"], role_ceiling="technician")
    headers = _bearer(secret)
    path = str(uuid4())

    def stage(version, content=None):
        return client.post(
            "/api/source-files",
            headers={**headers, "Idempotency-Key": str(uuid4())},
            data={"folder": "Controller", "watch_path": path, "version": version},
            files={
                "file": (
                    "run.csv",
                    content or PLAIN_CSV + f"{version + 1},0.3\n".encode(),
                    "text/csv",
                )
            },
        )

    return client, engine, stage, headers, minted["credential"]["id"]


def test_large_arrival_keeps_its_header_and_uses_the_inspection_worker(inbox):
    client, _, stage, _, _ = inbox
    data = PLAIN_CSV.ljust(50 * 1024 * 1024, b"\n")
    response = stage(1, data)
    assert response.status_code == 201, response.text
    (file,) = client.get("/api/source-files?inbox=true", headers=HUMAN).json()["items"]
    assert file["size_bytes"] == len(data)
    assert file["inbox"]["folder"] == "Controller"
    assert file["inbox"]["file_kind"] == "timeseries"
    path = f"/api/source-files/{file['id']}"
    pending = client.get(f"{path}/inspection", headers={**HUMAN, "Prefer": "return=representation"})
    assert pending.status_code == 202, pending.text
    job = f"{path}/jobs/{pending.json()['job_id']}"
    assert client.get(job, headers=HUMAN).json()["state"] == "queued"
    assert client.delete(job, headers=HUMAN).status_code == 204


def test_watched_copy_links_to_the_run_of_a_manual_upload(inbox):
    client, _, stage, _, _ = inbox
    manual = _plain_upload(
        client,
        headers={**HUMAN, "Idempotency-Key": str(uuid4())},
        filename="run.csv",
        content=PLAIN_CSV + b"2,0.3\n",
        run_id=str(FIRST_RUN),
    )
    assert manual.status_code == 202, manual.text
    _ingest()
    assert stage(1).status_code == 201
    assert stage(2).status_code == 201
    changed, copy = client.get("/api/source-files?inbox=true", headers=HUMAN).json()["items"]
    assert copy["duplicate"] == "ingested"
    assert copy["inbox"]["same_file"]["run_id"] == str(FIRST_RUN)
    assert "same_file" not in changed["inbox"]


def test_imported_version_follows_a_move_and_restore(inbox):
    client, _, stage, _, _ = inbox
    first = stage(1).json()["result"]["id"]
    response = client.post(
        "/api/upload",
        headers={**HUMAN, "Idempotency-Key": str(uuid4())},
        data={"staged_file_id": first, "new_run_name": "Vessel 2", "timezone": "UTC"},
    )
    assert response.status_code == 202, response.text
    _ingest()
    second = stage(2)
    assert second.status_code == 201

    def previous():
        (file,) = client.get("/api/source-files?inbox=true", headers=HUMAN).json()["items"]
        return file["inbox"]["previous"]

    source = response.json()
    assert previous() == {"version": 1, "run_id": source["run_id"], "processing": False}
    path = f"/api/data-sources/{source['data_source_id']}/change"
    move, _ = _review(client, HUMAN, path, "move", destination_id=str(FIRST_RUN))
    _confirm(client, keyed(HUMAN), path, move)
    assert previous()["run_id"] == str(FIRST_RUN)
    restore, _ = _review(client, HUMAN, path, "restore")
    _confirm(client, keyed(HUMAN), path, restore)
    assert previous()["run_id"] == source["run_id"]
    replace, _ = _review(
        client, HUMAN, path, "replace", staged_file_id=second.json()["result"]["id"]
    )
    _confirm(client, keyed(HUMAN), path, replace)
    assert stage(3).status_code == 201
    assert previous() == {"version": 2, "run_id": source["run_id"], "processing": False}


@pytest.mark.parametrize(
    "setting,capacity", [("INBOX_MAX_FILES", "1"), ("INBOX_MAX_BYTES", str(len(PLAIN_CSV) + 6))]
)
def test_workspace_inbox_limit_leaves_manual_staging_available(
    inbox, monkeypatch, setting, capacity
):
    client, _, stage, _, _ = inbox
    monkeypatch.setenv(setting, capacity)
    first = stage(1)
    assert first.status_code == 201
    blocked = stage(2)
    assert (blocked.status_code, blocked.json()["detail"]["code"]) == (409, "inbox_full")
    assert _stage(client, HUMAN).status_code == 201
    key = {**HUMAN, "Idempotency-Key": str(uuid4())}
    assert client.delete(
        f"/api/source-files/{first.json()['result']['id']}", headers=key
    ).is_success
    assert stage(2).status_code == 201


def test_credential_budget_precedes_audit_and_body_validation(inbox, monkeypatch):
    client, engine, _, headers, credential = inbox
    monkeypatch.setattr(limiter, "enabled", True)
    count = parse(STAGE_LIMIT).amount
    for i in range(count):
        response = (
            client.get("/api/source-files", headers=headers)
            if i % 2
            else client.post("/api/source-files", headers=headers)
        )
        assert response.status_code in (403, 422)
    assert client.get("/api/source-files", headers=headers).status_code == 429
    assert client.post("/api/source-files", headers=headers).status_code == 429
    with Session(engine) as db:
        assert (
            db.query(AuditLog)
            .filter(AuditLog.target_id == credential, AuditLog.action.in_(["refuse", "upload"]))
            .count()
            == count
        )


def test_folder_staging_does_not_spend_the_issuers_budget(inbox, monkeypatch):
    client, _, stage, _, _ = inbox
    monkeypatch.setattr(limiter, "enabled", True)
    limit = parse(STAGE_LIMIT).amount
    for version in range(1, limit + 1):
        assert stage(version).status_code == 201
    assert stage(limit + 1).status_code == 429
    assert _stage(client, HUMAN).status_code == 201


def test_downgrade_explains_revoked_grant(inbox, guarded_database):
    client, _, _, _, credential = inbox
    assert client.post(f"/api/api-tokens/{credential}/revoke", headers=HUMAN).is_success
    refused = _alembic(guarded_database, "downgrade", "run_quantities_20261231")
    assert refused.returncode != 0
    assert "including expired or revoked" in refused.stderr
