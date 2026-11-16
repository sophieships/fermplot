"""Staging a source file, reading and deleting it, and its expiry (#2035)."""

import hashlib
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import AuditLog, StagedSourceFile, TargetType
from app.services.reservation_sweep import sweep_once
from app.services.retained_backup import copy_required_files, enumerate_required_files
from tests.upload_fixtures import (
    PLAIN_CSV,
    _stage,
    _staged_reservation,
    _stored_files,
    _upload_capacity,
)
from tests.unit_resolution_support import keyed, prepare_ingest_env
from tests.workbook_fixtures import one_sheet

pytestmark = pytest.mark.integration

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
WORKBOOK_ROWS = [["Time (h)", "pH"], [0, 7.0], [1, 7.1]]
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06" + bytes(40)


@pytest.fixture
def staging(requires_postgres, monkeypatch, tmp_path):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    _upload_capacity(engine, tmp_path)
    return headers


def _staged(client, headers, **fields) -> str:
    response = _stage(client, headers, **fields)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _row(staged_id):
    with Session(engine) as db:
        return db.get(StagedSourceFile, UUID(staged_id))


@pytest.mark.parametrize(
    ("filename", "content", "media_type"),
    [
        ("export.csv", PLAIN_CSV, "text/csv"),
        ("Run 7.xlsx", one_sheet(WORKBOOK_ROWS), XLSX),
    ],
    ids=["csv", "xlsx"],
)
def test_a_staged_file_is_kept_unparsed_and_charged_until_it_is_read(
    staging, client, tmp_path, filename, content, media_type
):
    response = _stage(client, staging, content=content, filename=filename)

    assert response.status_code == 201, response.text
    staged_id = response.json()["result"]["id"]
    assert response.headers["Location"] == f"/api/source-files/{staged_id}"
    detail = client.get(f"/api/source-files/{staged_id}", headers=staging)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert (body["original_name"], body["size_bytes"], body["media_type"]) == (
        filename,
        len(content),
        media_type,
    )
    with Session(engine) as db:
        stamps = db.get(StagedSourceFile, UUID(staged_id))
        assert stamps.expires_at - stamps.created_at == timedelta(days=7)
    assert _stored_files(tmp_path) == [f"{staged_id}_staged"]
    assert (tmp_path / f"{staged_id}_staged").read_bytes() == content
    assert _staged_reservation(engine, staged_id) == ("active", len(content), len(content))


@pytest.mark.parametrize(
    ("filename", "content", "status", "code"),
    [
        ("export.xls", b"\xd0\xcf\x11\xe0", 422, "layout_workbook_format_unsupported"),
        ("export.XLSB", b"PK\x03\x04", 422, "layout_workbook_format_unsupported"),
        ("report.pdf", b"%PDF-1.7", 422, "source_file_type_unsupported"),
        ("export.xlsx", PLAIN_CSV, 415, None),
        ("export.csv", PNG, 415, None),
    ],
)
def test_a_file_no_upload_reads_is_refused_before_anything_is_stored(
    staging, client, tmp_path, filename, content, status, code
):
    response = _stage(client, staging, content=content, filename=filename)

    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code
    assert _stored_files(tmp_path) == []
    with Session(engine) as db:
        assert db.query(StagedSourceFile).count() == 0


def test_staged_files_page_newest_first_behind_a_scoped_cursor(staging, client):
    staged = [_staged(client, staging, filename=f"export-{index}.csv") for index in range(3)]

    first = client.get("/api/source-files", params={"limit": 2}, headers=staging)
    assert first.status_code == 200, first.text
    assert [item["id"] for item in first.json()["items"]] == staged[:0:-1]
    cursor = first.json()["next_cursor"]
    second = client.get("/api/source-files", params={"limit": 2, "cursor": cursor}, headers=staging)
    assert [item["id"] for item in second.json()["items"]] == staged[:1]
    assert second.json()["next_cursor"] is None
    refused = client.get(
        "/api/source-files", params={"cursor": "bm90LWEtY3Vyc29y"}, headers=staging
    )
    assert (refused.status_code, refused.json()) == (422, {"detail": {"code": "invalid_cursor"}})


def test_deleting_a_staged_file_removes_its_bytes_and_returns_its_charge(staging, client, tmp_path):
    staged_id = _staged(client, staging)
    key = keyed(staging)

    deleted = client.delete(f"/api/source-files/{staged_id}", headers=key)

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["result"] == {"kind": "staged_source_file", "id": staged_id}
    assert _row(staged_id) is None
    assert _stored_files(tmp_path) == []
    assert _staged_reservation(engine, staged_id) == ("abandoned", 0, 0)
    assert client.get(f"/api/source-files/{staged_id}", headers=staging).status_code == 404
    replay = client.delete(f"/api/source-files/{staged_id}", headers=key)
    assert (replay.status_code, replay.headers["Command-Replayed"]) == (200, "true")
    again = client.delete(f"/api/source-files/{staged_id}", headers=keyed(staging))
    assert (again.status_code, again.json()) == (404, {"detail": {"code": "not_found"}})
    with Session(engine) as db:
        audits = db.query(AuditLog.action).filter(
            AuditLog.target_type == TargetType.UPLOAD, AuditLog.target_id == staged_id
        )
        assert sorted(action for (action,) in audits) == ["create", "delete"]


def test_an_expired_staged_file_is_unreadable_then_swept_from_disk_and_reservation(
    staging, client, tmp_path, backdate_row
):
    kept = _staged(client, staging, filename="kept.csv")
    expired = _staged(client, staging, filename="expired.csv")
    for staged_id in (kept, expired):
        reservation = _staged_reservation_id(staged_id)
        backdate_row(
            "scientific_storage_reservations", reservation, timedelta(days=2), "created_at"
        )
    backdate_row(
        "staged_source_files", UUID(expired), timedelta(days=8), "created_at", "expires_at"
    )

    assert client.get(f"/api/source-files/{expired}", headers=staging).status_code == 404
    listed = client.get("/api/source-files", headers=staging).json()["items"]
    assert [item["id"] for item in listed] == [kept]

    sweep_once(engine, storage_root=tmp_path, older_than=timedelta(hours=24))

    assert _row(expired) is None
    assert _staged_reservation(engine, expired) == ("abandoned", 0, len(PLAIN_CSV))
    assert _staged_reservation(engine, kept)[0] == "active"
    assert _stored_files(tmp_path) == [f"{kept}_staged"]


def test_a_sweep_passes_over_a_row_a_promotion_holds_and_takes_it_next_time(
    staging, client, tmp_path, backdate_row
):
    held, free = (_staged(client, staging, filename=name) for name in ("held.csv", "free.csv"))
    for staged_id in (held, free):
        backdate_row(
            "staged_source_files", UUID(staged_id), timedelta(days=8), "created_at", "expires_at"
        )

    with Session(engine) as promotion:
        promotion.scalar(
            select(StagedSourceFile).where(StagedSourceFile.id == UUID(held)).with_for_update()
        )
        sweep_once(engine, storage_root=tmp_path, older_than=timedelta(hours=24))
        assert _row(free) is None
        assert _staged_reservation(engine, free)[0] == "abandoned"
        promotion.rollback()

    assert _stored_files(tmp_path) == [f"{held}_staged"]
    assert _staged_reservation(engine, held)[0] == "active"
    sweep_once(engine, storage_root=tmp_path, older_than=timedelta(hours=24))
    assert _row(held) is None
    assert _stored_files(tmp_path) == []


def test_a_backup_copies_a_staged_file_and_checks_its_digest(staging, client, tmp_path):
    staged_id = _staged(client, staging)
    bundle = tmp_path / "bundle"
    unavailable: list[str] = []

    with Session(engine) as db:
        required = enumerate_required_files(db, storage_root=tmp_path, checkpoint=lambda: None)
    copied = list(
        copy_required_files(
            required.values(),
            storage_root=tmp_path,
            staging=bundle,
            unavailable=unavailable,
            checkpoint=lambda: None,
        )
    )

    assert unavailable == []
    assert [(file.key, file.sha256) for file in copied] == [
        (f"{staged_id}_staged", hashlib.sha256(PLAIN_CSV).hexdigest())
    ]
    assert (bundle / "files" / f"{staged_id}_staged").read_bytes() == PLAIN_CSV


def _staged_reservation_id(staged_id):
    row = _row(staged_id)
    assert row is not None and row.reservation_id is not None
    return row.reservation_id
