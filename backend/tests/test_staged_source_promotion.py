"""Promoting a staged source file into an upload and its ingestion job (#2035)."""

from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import canonical_json
from app.db.database import SessionLocal, engine
from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementRaw,
    StagedSourceFile,
    UploadedFile,
)
from app.workers.ingestion import IngestionWorker
from tests.upload_fixtures import (
    PLAIN_CSV,
    _receipts,
    _stage,
    _staged_reservation,
    _stored_files,
    _upload_capacity,
)
from tests.unit_resolution_support import adopt_default_units, create_run, keyed, prepare_ingest_env
from tests.workbook_fixtures import ELAPSED, one_sheet

pytestmark = pytest.mark.integration

WORKBOOK = one_sheet([["Time (h)", "pH"], [0, 7.0], [1, 7.1], [2, 7.25]])
CASES = {
    "csv": ("export.csv", PLAIN_CSV, {}),
    "xlsx": ("Run 7.xlsx", WORKBOOK, {"layout_profile": canonical_json(ELAPSED)}),
}


@pytest.fixture
def promoting(requires_postgres, monkeypatch, tmp_path):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    adopt_default_units({"ph": "pH"})
    _upload_capacity(engine, tmp_path)
    return headers


def _staged(client, headers, filename, content) -> str:
    response = _stage(client, headers, content=content, filename=filename)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _promote(client, headers, staged_id, run_id, *, key=None, **form):
    fields = {"run_id": run_id, "timezone": "UTC", "staged_file_id": staged_id, **form}
    return client.post(
        "/api/upload",
        files={name: (None, value) for name, value in fields.items()},
        headers=keyed(headers, key),
    )


def _direct(client, headers, filename, content, run_id, **form):
    return client.post(
        "/api/upload",
        data={"run_id": run_id, "timezone": "UTC", **form},
        files={"file": (filename, content, "application/octet-stream")},
        headers=keyed(headers),
    )


def _ingest() -> None:
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None


def _ingested(job_id: str) -> dict:
    with Session(engine) as db:
        job = db.get(IngestionJob, UUID(job_id))
        source = db.get(DataSource, job.data_source_id)
        uploaded = db.get(UploadedFile, source.uploaded_file_id)
        records = db.query(MeasurementRaw).filter(MeasurementRaw.job_id == job.id)
        return {
            "job": (job.status, job.error_message),
            "source": (
                source.source_type,
                source.source_kind,
                source.parser_version,
                source.interpretation_options,
                source.interpretation_fingerprint,
                source.source_name,
                source.checksum,
            ),
            "file": (uploaded.filename, uploaded.file_size, uploaded.status),
            "records": sorted(
                (row.row_index, row.column_name, row.value_numeric, row.unit_raw) for row in records
            ),
        }


def _staged_row(staged_id):
    with Session(engine) as db:
        return db.get(StagedSourceFile, UUID(staged_id))


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_promoted_staged_file_ingests_exactly_as_a_direct_upload_of_its_bytes(
    promoting, client, tmp_path, case
):
    filename, content, form = CASES[case]
    staged_id = _staged(client, promoting, filename, content)
    direct = _direct(client, promoting, filename, content, create_run(f"direct {case}"), **form)
    promoted = _promote(client, promoting, staged_id, create_run(f"promoted {case}"), **form)

    assert direct.status_code == 202, direct.text
    assert promoted.status_code == 202, promoted.text
    assert promoted.json()["file_id"] == staged_id
    _ingest()
    _ingest()
    assert _ingested(promoted.json()["job_id"]) == _ingested(direct.json()["job_id"])
    assert _ingested(promoted.json()["job_id"])["job"] == ("completed", None)
    assert _staged_row(staged_id) is None
    assert client.get(f"/api/source-files/{staged_id}", headers=promoting).status_code == 404
    with Session(engine) as db:
        stored = db.get(UploadedFile, UUID(staged_id)).file_path
    assert (tmp_path / stored).read_bytes() == content
    assert f"{staged_id}_staged" not in _stored_files(tmp_path)
    assert _staged_reservation(engine, staged_id) == ("published", 0, 0)


def test_a_consumed_staged_file_replays_its_promotion_and_refuses_a_second_one(promoting, client):
    staged_id = _staged(client, promoting, "export.csv", PLAIN_CSV)
    run_id = create_run("promoted once")
    key = "promote-once"

    first = _promote(client, promoting, staged_id, run_id, key=key)
    replay = _promote(client, promoting, staged_id, run_id, key=key)
    second = _promote(client, promoting, staged_id, create_run("promoted twice"))

    assert first.status_code == 202, first.text
    assert (replay.status_code, replay.headers.get("Command-Replayed")) == (202, "true")
    assert replay.json()["job_id"] == first.json()["job_id"]
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "staged_file_consumed"
    assert _receipts(engine) == [(202, "ingestion_job", first.json()["job_id"])]
    with Session(engine) as db:
        assert db.query(UploadedFile).count() == 1


@pytest.mark.parametrize("form", [{}, {"force_reprocess": "true"}], ids=["plain", "reprocess"])
def test_a_consumed_staged_file_is_refused_in_the_run_that_holds_its_bytes(
    promoting, client, form
):
    staged_id = _staged(client, promoting, "export.csv", PLAIN_CSV)
    run_id = create_run("holds the bytes")
    first = _promote(client, promoting, staged_id, run_id)
    assert first.status_code == 202, first.text
    _ingest()

    again = _promote(client, promoting, staged_id, run_id, **form)

    assert again.status_code == 409, again.text
    assert again.json()["detail"]["code"] == "staged_file_consumed"
    with Session(engine) as db:
        assert db.query(IngestionJob).count() == 1


@pytest.mark.parametrize(
    ("filename", "content", "form", "status", "code"),
    [
        ("Run 7.xlsx", WORKBOOK, {}, 422, "layout_workbook_profile_required"),
        ("export.csv", PLAIN_CSV, {"run_id": "00000000-0000-4000-8000-00000000dead"}, 404, None),
        (
            "export.csv",
            PLAIN_CSV,
            {"layout_profile": '{"grammar_version": 1}'},
            422,
            "layout_profile_invalid",
        ),
    ],
    ids=["unprofiled-workbook", "missing-run", "invalid-profile"],
)
def test_a_refused_promotion_leaves_the_staged_file_charged_and_in_place(
    promoting, client, tmp_path, filename, content, form, status, code
):
    staged_id = _staged(client, promoting, filename, content)
    before = _stored_files(tmp_path)

    refused = _promote(
        client, promoting, staged_id, form.pop("run_id", create_run("target")), **form
    )

    assert refused.status_code == status, refused.text
    if code is not None:
        assert refused.json()["detail"]["code"] == code
    assert _staged_row(staged_id) is not None
    assert _stored_files(tmp_path) == before
    assert _staged_reservation(engine, staged_id) == ("active", len(content), len(content))
    with Session(engine) as db:
        assert db.query(UploadedFile).count() == 0
    retried = _promote(
        client,
        promoting,
        staged_id,
        create_run("retried"),
        **({"layout_profile": canonical_json(ELAPSED)} if filename.endswith(".xlsx") else {}),
    )
    assert retried.status_code == 202, retried.text


@pytest.mark.parametrize(
    "fields",
    [
        {"timezone": "UTC"},
        {"timezone": "UTC", "staged_file_id": "00000000-0000-4000-8000-00000000beef"},
    ],
)
def test_an_upload_names_exactly_one_source(promoting, client, fields):
    files = {name: (None, value) for name, value in fields.items()}
    if "staged_file_id" in fields:
        files["file"] = ("export.csv", PLAIN_CSV, "text/csv")

    response = client.post("/api/upload", files=files, headers=keyed(promoting))

    assert (response.status_code, response.json()) == (
        422,
        {"detail": {"code": "upload_source_invalid"}},
    )
