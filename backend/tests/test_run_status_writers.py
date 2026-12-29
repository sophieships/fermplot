"""Every run status writer moves only from the status it read and leaves one audit row."""

from uuid import UUID

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal, engine
from app.models.domain import AuditLog, Run
from app.services.ingestion_pipeline import IngestionPipeline
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

GOOD_CSV = "Time (h),Glucose (g/L),OD 600\n0,13.0,0.10\n2,15.0,0.25\n"
LATER_CSV = "Time (h),Glucose (g/L),OD 600\n0,12.0,0.12\n2,14.0,0.30\n"
UNMATCHED_CSV = "Time (h),Mystery probe\n0,1.0\n2,2.0\n"


@pytest.fixture
def auth(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _draft_run(name: str) -> str:
    with SessionLocal() as db:
        run = Run(workspace_id=INGEST_WORKSPACE_ID, name=name, status="draft", timezone="UTC")
        db.add(run)
        db.commit()
        return str(run.id)


def _status(run_id: str) -> str:
    with SessionLocal() as db:
        return db.get_one(Run, UUID(run_id)).status


def _status_moves(run_id: str) -> list[tuple[str, str]]:
    with SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "run", AuditLog.target_id == run_id)
            .order_by(AuditLog.id)
            .all()
        )
    return [
        (row.before_json["status"], row.after_json["status"])
        for row in rows
        if row.before_json is not None
        and row.before_json.get("status") != (row.after_json or {}).get("status")
    ]


def _demotion(run_id: str) -> tuple[bool, list[tuple[bool, bool]]]:
    with SessionLocal() as db:
        flag = bool((db.get_one(Run, UUID(run_id)).run_metadata or {}).get("ingestion_incomplete"))
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "run", AuditLog.target_id == run_id)
            .order_by(AuditLog.id)
            .all()
        )
    return flag, [
        (row.before_json["ingestion_incomplete"], row.after_json["ingestion_incomplete"])
        for row in rows
        if "ingestion_incomplete" in (row.before_json or {})
    ]


def test_an_ingestion_completes_its_draft_run_with_one_audit_row(auth, client):
    run_id = _draft_run("first generation")

    ingest(client, auth, "good.csv", GOOD_CSV, run_id)

    assert _status(run_id) == "completed"
    assert _status_moves(run_id) == [("draft", "completed")]


def _archive_before(monkeypatch, method_name: str, run_id: str) -> None:
    original = getattr(IngestionPipeline, method_name)

    def archive_first(pipeline, *args, **kwargs):
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '5s'"))
            connection.execute(
                text("UPDATE runs SET status = 'archived' WHERE id = :run_id"),
                {"run_id": run_id},
            )
        return original(pipeline, *args, **kwargs)

    monkeypatch.setattr(IngestionPipeline, method_name, archive_first)


def test_a_run_archived_while_its_result_publishes_stays_archived(auth, client, monkeypatch):
    run_id = _draft_run("archived mid-publication")
    _archive_before(monkeypatch, "_publish_run_time_axis", run_id)

    ingest(client, auth, "good.csv", GOOD_CSV, run_id)

    assert _status(run_id) == "archived"
    assert _status_moves(run_id) == []


def test_a_run_archived_while_an_empty_ingestion_finishes_stays_archived(auth, client, monkeypatch):
    run_id = create_run("archived mid-demotion")
    _archive_before(monkeypatch, "_complete_job", run_id)

    ingest(client, auth, "unmatched.csv", UNMATCHED_CSV, run_id)

    assert _status(run_id) == "archived"
    assert _status_moves(run_id) == []


def test_an_empty_ingestion_demotes_and_a_rerun_restores_each_with_one_audit_row(auth, client):
    run_id = create_run("demoted then restored")

    ingest(client, auth, "unmatched.csv", UNMATCHED_CSV, run_id)
    assert _status(run_id) == "draft"
    assert _status_moves(run_id) == [("completed", "draft")]
    assert _demotion(run_id) == (True, [(False, True)])

    ingest(client, auth, "good.csv", GOOD_CSV, run_id)
    assert _status(run_id) == "completed"
    assert _status_moves(run_id) == [("completed", "draft"), ("draft", "completed")]
    assert _demotion(run_id) == (False, [(False, True), (True, False)])


def _demote_then_archive_during_rerun(client, auth, monkeypatch, name: str) -> str:
    run_id = create_run(name)
    ingest(client, auth, "unmatched.csv", UNMATCHED_CSV, run_id)
    with monkeypatch.context() as patched:
        _archive_before(patched, "_publish_run_time_axis", run_id)
        ingest(client, auth, "good.csv", GOOD_CSV, run_id)
    return run_id


def _patch_status(client, auth: str, run_id: str, status: str) -> None:
    response = client.patch(
        f"/api/runs/{run_id}",
        json={"status": status, "change_reason": "correction"},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 200, response.text


def test_a_run_archived_before_its_rerun_keeps_its_demotion_until_a_rerun_restores_it(
    auth, client, monkeypatch
):
    run_id = _demote_then_archive_during_rerun(client, auth, monkeypatch, "via draft")
    assert _status(run_id) == "archived"
    assert _demotion(run_id) == (True, [(False, True)])

    _patch_status(client, auth, run_id, "draft")
    ingest(client, auth, "later.csv", LATER_CSV, run_id)

    assert _status(run_id) == "completed"
    assert _demotion(run_id) == (False, [(False, True), (True, False)])


def test_a_rerun_clears_the_demotion_of_a_run_already_restored_as_completed(
    auth, client, monkeypatch
):
    run_id = _demote_then_archive_during_rerun(client, auth, monkeypatch, "via completed")
    _patch_status(client, auth, run_id, "completed")
    assert _demotion(run_id) == (True, [(False, True)])

    ingest(client, auth, "later.csv", LATER_CSV, run_id)

    assert _status(run_id) == "completed"
    assert _demotion(run_id) == (False, [(False, True), (True, False)])
    assert _status_moves(run_id) == [("completed", "draft"), ("archived", "completed")]


def test_an_empty_ingestion_leaves_a_run_with_curated_data_completed(auth, client):
    run_id = _draft_run("keeps its generation")
    ingest(client, auth, "good.csv", GOOD_CSV, run_id)

    ingest(client, auth, "unmatched.csv", UNMATCHED_CSV, run_id)

    assert _status(run_id) == "completed"
    assert _status_moves(run_id) == [("draft", "completed")]


def test_an_archived_run_with_curated_data_restores_as_completed(auth, client):
    run_id = _draft_run("restored with data")
    ingest(client, auth, "good.csv", GOOD_CSV, run_id)
    headers = {"Authorization": auth}

    archived = client.delete(
        f"/api/runs/{run_id}", params={"change_reason": "cleanup"}, headers=keyed(headers)
    )
    assert archived.status_code == 200, archived.text
    restored = client.patch(
        f"/api/runs/{run_id}",
        json={"status": "completed", "change_reason": "correction"},
        headers=keyed(headers),
    )

    assert restored.status_code == 200, restored.text
    assert _status(run_id) == "completed"
    assert _status_moves(run_id) == [
        ("draft", "completed"),
        ("completed", "archived"),
        ("archived", "completed"),
    ]


def test_the_run_read_says_whether_the_run_has_a_curated_generation(auth, client):
    headers = {"Authorization": auth}
    empty = _draft_run("no generation")
    curated = _draft_run("with generation")
    ingest(client, auth, "good.csv", GOOD_CSV, curated)

    reads = {
        run_id: client.get(f"/api/runs/{run_id}", headers=headers).json()
        for run_id in (empty, curated)
    }

    assert reads[empty]["has_curated_generation"] is False
    assert reads[curated]["has_curated_generation"] is True
