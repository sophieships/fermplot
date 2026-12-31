"""Ingesting many staged files of one approved layout, each under its own upload command (#2046)."""

import hashlib
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    CommandReceipt,
    Experiment,
    ExperimentDesignUnit,
    MeasurementChannel,
    Run,
    SourceFileBatchFile,
)
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import HOURS, document, value
from tests.migration_fixtures import _refused, postgres_error
from tests.planning_fixtures import _design_seed
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _drain_approved_tables
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    _approved_revision,
    _plain_upload,
    _stage,
    _upload_capacity,
    ingested_channel_source,
    other_workspace,
)

pytestmark = pytest.mark.integration

OTHER_LAYOUT = b"Time (h),pH\n0,7.0\n1,7.1\n"
WORDY = ["Time (h)", "Vessel", "Operator", "Batch", "Media", "Note", "OD 600"]


@pytest.fixture
def batching(planning, monkeypatch, tmp_path):
    client, engine, _ = planning
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    _upload_capacity(engine, tmp_path)
    return client, engine


def _readings(first: float, *, bad: bool = False) -> bytes:
    second = "x" if bad else f"{first * 2:.2f}"
    return f"Time (h),OD 600\n0,{first:.2f}\n1,{second}\n".encode()


def _staged(client, content: bytes, filename: str) -> str:
    response = _stage(client, {}, content=content, filename=filename)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _revision(client) -> str:
    example = _staged(client, _readings(0.05), "example.csv")
    return _approved_revision(client, {}, example)[1]


def _listed(client, revision_id: str) -> dict[str, dict]:
    response = client.get("/api/source-files", params={"source_profile_revision_id": revision_id})
    assert response.status_code == 200, response.text
    return {row["original_name"]: row for row in response.json()["items"]}


def _plan(client, revision_id: str, rows: list[dict], *, key=None, etags=None):
    return client.post(
        "/api/source-file-batches",
        headers=keyed({}, key),
        json={
            "source_profile_revision_id": revision_id,
            "rows": rows,
            "experiment_etags": etags or {},
        },
    )


def _ingest(client, batch_id: str) -> dict:
    response = client.post(f"/api/source-file-batches/{batch_id}/ingest")
    assert response.status_code == 200, response.text
    return response.json()


def _run(engine, name: str) -> str:
    with Session(engine) as db:
        run = Run(
            workspace_id=DEVELOPMENT_SANDBOX_ID, name=name, status="completed", timezone="UTC"
        )
        db.add(run)
        db.commit()
        return str(run.id)


def _drain(engine, jobs: int, *, refused: int = 0) -> None:
    raised = 0
    for _ in range(jobs):
        with Session(engine) as db:
            try:
                assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
            except CodedIngestionInputError:
                raised += 1
    assert raised == refused


def _upload_receipts(engine) -> int:
    with Session(engine) as db:
        return db.scalar(
            select(func.count())
            .select_from(CommandReceipt)
            .where(CommandReceipt.operation == "uploads.create")
        )


def test_a_batch_ingests_each_file_to_a_run_a_new_run_or_a_planned_unit(batching):
    client, engine = batching
    revision_id = _revision(client)
    existing = _run(engine, "Vessel 1")
    names = ["V1_a.csv", "V2_a.csv", "V3_a.csv", "V4_a.csv"]
    staged = {
        name: _staged(client, _readings(0.1 * (index + 1), bad=index == 3), name)
        for index, name in enumerate(names)
    }
    again = _staged(client, _readings(0.1), "V1_copy.csv")
    _staged(client, OTHER_LAYOUT, "ph.csv")
    experiment_id, _, units = _design_seed(client)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    with Session(engine) as db:
        revision = db.get_one(Experiment, UUID(experiment_id)).record_revision

    listed = _listed(client, revision_id)
    assert set(listed) == {"example.csv", *names, "V1_copy.csv"}
    assert listed["V1_copy.csv"]["duplicate"] == "staged"
    assert listed["V1_a.csv"]["duplicate"] is None
    unit = {"experiment_id": experiment_id, "unit_id": units[0]["id"]}
    rows = [
        {"source_file_id": staged["V1_a.csv"], "run_id": existing, "timezone": "UTC"},
        {"source_file_id": staged["V2_a.csv"], "new_run_name": " Vessel 2 ", "timezone": "UTC"},
        {"source_file_id": staged["V3_a.csv"], "destination": unit, "timezone": "UTC"},
        {"source_file_id": staged["V4_a.csv"], "new_run_name": "Vessel 4", "timezone": "UTC"},
        {"source_file_id": again, "new_run_name": "Vessel 1 again", "timezone": "UTC"},
    ]

    plan = _plan(client, revision_id, rows, key="batch-once", etags={experiment_id: etag})
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    assert plan.json()["operation"] == "source_files.batch"
    assert (
        _plan(client, revision_id, rows, key="batch-once", etags={experiment_id: etag}).json()[
            "result"
        ]["id"]
        == batch_id
    )
    assert _upload_receipts(engine) == 0

    stepped = _ingest(client, batch_id)
    assert [entry["status"] for entry in stepped["files"]] == ["ingesting"] * 4 + ["skipped"]
    assert _upload_receipts(engine) == 4
    assert _ingest(client, batch_id) == stepped
    assert _upload_receipts(engine) == 4
    _drain(engine, 4, refused=1)

    outcome = client.get(f"/api/source-file-batches/{batch_id}").json()
    assert [entry["status"] for entry in outcome["files"]] == [
        "ingested",
        "ingested",
        "ingested",
        "failed",
        "skipped",
    ]
    assert (outcome["ingested"], outcome["failed"], outcome["skipped"], outcome["pending"]) == (
        3,
        1,
        1,
        0,
    )
    assert outcome["files"][0]["run"]["id"] == existing
    assert outcome["files"][1]["run"]["name"] == "Vessel 2"
    failed = outcome["files"][3]["reason"]
    assert failed["code"] == "value_not_numeric"
    assert "'x' is not a number" in failed["message"]
    assert outcome["files"][4]["reason"]["code"] == "duplicate_staged"
    assert outcome["reasons"] == [
        {"status": "failed", "code": "value_not_numeric", "count": 1},
        {"status": "skipped", "code": "duplicate_staged", "count": 1},
    ]
    with Session(engine) as db:
        bound = db.get_one(ExperimentDesignUnit, UUID(units[0]["id"])).current_run_id
        assert str(bound) == outcome["files"][2]["run"]["id"]
        assert db.get_one(Experiment, UUID(experiment_id)).record_revision == revision + 1
        channels = db.scalars(
            select(MeasurementChannel.value).where(MeasurementChannel.run_id == UUID(existing))
        ).all()
        readings = [value for values in channels for value in values]
        assert sorted(readings) == pytest.approx([0.1, 0.2])
    assert set(_listed(client, revision_id)) == {"example.csv", "V1_copy.csv"}
    assert _listed(client, revision_id)["V1_copy.csv"]["duplicate"] == "ingested"


def test_a_batch_with_a_bad_row_is_refused_whole_naming_each_row(batching):
    client, engine = batching
    revision_id = _revision(client)
    taken = _run(engine, "Taken")
    first, second, third = (
        _staged(client, _readings(0.1 * index), f"R{index}.csv") for index in (1, 2, 3)
    )
    other = _staged(client, OTHER_LAYOUT, "ph.csv")

    refused = _plan(
        client,
        revision_id,
        [
            {"source_file_id": first, "new_run_name": "Twin"},
            {"source_file_id": second, "new_run_name": "Twin"},
            {"source_file_id": third, "new_run_name": "Taken"},
            {"source_file_id": other, "new_run_name": "pH"},
            {"source_file_id": first, "run_id": taken},
            {"source_file_id": third},
        ],
    )

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "source_file_batch_invalid"
    assert [(error["pointer"], error["code"]) for error in detail["errors"]] == [
        ("/rows/1", "run_name_repeated"),
        ("/rows/2", "run_name_taken"),
        ("/rows/3", "layout_not_matched"),
        ("/rows/4", "source_file_repeated"),
        ("/rows/5", "source_file_repeated"),
    ]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(SourceFileBatchFile)) == 0
    hidden = _plan(client, revision_id, [{"source_file_id": str(uuid4()), "run_id": taken}])
    assert hidden.status_code == 404, hidden.text
    zoned = _plan(
        client, revision_id, [{"source_file_id": first, "new_run_name": "Z", "timezone": "Mars/X"}]
    )
    assert zoned.status_code == 422, zoned.text
    assert zoned.json()["detail"] == {
        "code": "invalid_source_file_batch_request",
        "message": "Check the request fields and try again.",
    }


def test_a_file_only_its_revision_s_layout_reads_is_listed_under_that_revision(batching):
    client, engine = batching
    unread = {"role": "unread", "reason": "comment"}
    layout = document(WORDY, [HOURS, *[unread] * 5, value()])
    rows = "".join(f"{hour},V1,Ann,B7,LB,ok,0.{hour + 1}\n" for hour in range(2))
    content = (",".join(WORDY) + "\n" + rows).encode()
    first = _staged(client, content, "first.csv")
    _staged(client, content.replace(b"OD 600", b"pH"), "different.csv")
    revision_id = _approved_revision(client, {}, first, layout)[1]

    _staged(client, content + b"2,V1,Ann,B7,LB,ok,0.3\n", "second.csv")
    _drain_approved_tables(engine)

    assert set(_listed(client, revision_id)) == {"first.csv", "second.csv"}


def _codes(outcome: dict) -> list[tuple[str, str | None]]:
    return [(entry["status"], (entry["reason"] or {}).get("code")) for entry in outcome["files"]]


def test_files_refused_at_ingest_are_recorded_and_the_others_go_on(batching):
    client, engine = batching
    revision_id = _revision(client)
    run_id = _run(engine, "Deleted later")
    experiment_id, _, units = _design_seed(client)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    gone, renamed, to_run, to_unit, kept = (
        _staged(client, _readings(0.1 * index), f"R{index}.csv") for index in range(1, 6)
    )
    unit = {"experiment_id": experiment_id, "unit_id": units[0]["id"]}
    plan = _plan(
        client,
        revision_id,
        [
            {"source_file_id": gone, "new_run_name": "Gone"},
            {"source_file_id": renamed, "new_run_name": "Claimed later"},
            {"source_file_id": to_run, "run_id": run_id},
            {"source_file_id": to_unit, "destination": unit},
            {"source_file_id": kept, "new_run_name": "Kept"},
        ],
        etags={experiment_id: etag},
    )
    assert plan.status_code == 201, plan.text
    assert client.delete(f"/api/source-files/{gone}", headers=keyed({})).status_code == 200
    _run(engine, "Claimed later")
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run_id})
        connection.execute(
            text("DELETE FROM experiment_design_units WHERE id = :id"), {"id": units[0]["id"]}
        )

    outcome = _ingest(client, plan.json()["result"]["id"])

    assert [entry["position"] for entry in outcome["files"]] == [0, 1, 2, 3, 4]
    assert _codes(outcome) == [
        ("failed", "staged_file_missing"),
        ("failed", "run_name_taken"),
        ("failed", "not_found"),
        ("failed", "not_found"),
        ("ingesting", None),
    ]


def test_a_file_whose_bytes_were_ingested_after_planning_is_skipped(batching):
    client, engine = batching
    revision_id = _revision(client)
    copied, elsewhere = _readings(0.1), _readings(0.2)
    plan = _plan(
        client,
        revision_id,
        [
            {"source_file_id": _staged(client, copied, "copied.csv"), "new_run_name": "Copied"},
            {"source_file_id": _staged(client, elsewhere, "other.csv"), "new_run_name": "Other"},
        ],
    )
    assert plan.status_code == 201, plan.text
    uploaded = _plain_upload(client, content=copied, filename="copy.csv")
    assert uploaded.status_code == 202, uploaded.text
    _drain(engine, 1)
    other = other_workspace()
    with Session(engine) as db:
        ingested_channel_source(db, other).source.checksum = hashlib.sha256(elsewhere).hexdigest()
        db.commit()

    outcome = _ingest(client, plan.json()["result"]["id"])

    assert _codes(outcome) == [("skipped", "duplicate_ingested"), ("ingesting", None)]
    assert outcome["files"][0]["job_id"] is None


def test_a_run_a_batch_refused_or_skipped_a_file_for_can_be_deleted(batching):
    client, engine = batching
    revision_id = _revision(client)
    refused_into, skipped_into = _run(engine, "Refused into"), _run(engine, "Skipped into")
    gone = _staged(client, _readings(0.1), "gone.csv")
    copied = _readings(0.2)
    plan = _plan(
        client,
        revision_id,
        [
            {"source_file_id": gone, "run_id": refused_into},
            {"source_file_id": _staged(client, copied, "copied.csv"), "run_id": skipped_into},
        ],
    )
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    assert client.delete(f"/api/source-files/{gone}", headers=keyed({})).status_code == 200
    uploaded = _plain_upload(client, content=copied, filename="copy.csv")
    assert uploaded.status_code == 202, uploaded.text
    stopped = [("failed", "staged_file_missing"), ("skipped", "duplicate_ingested")]
    assert _codes(_ingest(client, batch_id)) == stopped

    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM runs WHERE id IN (:refused, :skipped)"),
            {"refused": refused_into, "skipped": skipped_into},
        )

    outcome = client.get(f"/api/source-file-batches/{batch_id}").json()
    assert _codes(outcome) == stopped
    assert [entry["run_id"] for entry in outcome["files"]] == [None, None]
    pointed = "UPDATE source_file_batch_files SET run_id = :run WHERE receipt_id = :batch"
    another = _run(engine, "Another")
    assert _refused(engine, pointed, {"run": another, "batch": batch_id})[0] == "23514"
    recoded = "UPDATE source_file_batch_files SET code = 'changed' WHERE receipt_id = :batch"
    assert _refused(engine, recoded, {"batch": batch_id})[0] == "23514"


def test_the_database_refuses_a_batch_file_with_a_foreign_staged_file_or_no_run(batching):
    client, engine = batching
    revision_id = _revision(client)
    first, second = (_staged(client, _readings(0.1 * index), f"R{index}.csv") for index in (1, 2))
    plan = _plan(client, revision_id, [{"source_file_id": first, "new_run_name": "First"}])
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    foreign = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO staged_source_files "
                "(id, workspace_id, original_name, file_path, size_bytes, sha256, media_type, "
                "staged_by, expires_at) "
                "SELECT :foreign, :other, original_name, 'foreign.csv', size_bytes, sha256, "
                "media_type, staged_by, expires_at FROM staged_source_files WHERE id = :second"
            ),
            {"foreign": foreign, "other": other_workspace(), "second": second},
        )
    insert = (
        "INSERT INTO source_file_batch_files "
        "(workspace_id, receipt_id, position, source_file_id, filename, "
        "source_profile_revision_id, place, new_run_name) "
        "SELECT workspace_id, receipt_id, 1, :staged, 'R2.csv', source_profile_revision_id, "
        ":place, :name FROM source_file_batch_files WHERE receipt_id = :batch"
    )
    row = {"staged": second, "batch": batch_id, "place": "new_run", "name": "Second"}

    assert _refused(engine, insert, {**row, "staged": foreign})[0] == "23514"
    assert _refused(engine, insert, {**row, "place": "run", "name": None})[0] == "23514"
    assert _refused(engine, insert, {**row, "name": " Second"}) == (
        "23514",
        "chk_source_file_batch_files_place",
    )
    missing_receipt = insert.replace(
        "SELECT workspace_id, receipt_id,", "SELECT workspace_id, :receipt,"
    )
    with engine.begin() as connection:
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        with pytest.raises(IntegrityError) as missing:
            connection.execute(text(missing_receipt), {**row, "receipt": uuid4()})
        assert postgres_error(missing.value).diag.constraint_name == (
            "source_file_batch_files_receipt_id_fkey"
        )
    with engine.begin() as connection:
        connection.execute(text(insert), row)
    planned = client.get(f"/api/source-file-batches/{batch_id}").json()
    assert [entry["source_file_id"] for entry in planned["files"]] == [first, second]


def test_the_database_refuses_a_queued_batch_file_without_its_data_source(batching):
    client, engine = batching
    revision_id = _revision(client)
    staged = _staged(client, _readings(0.1), "R1.csv")
    plan = _plan(client, revision_id, [{"source_file_id": staged, "new_run_name": "Queued"}])
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    other = other_workspace()
    with Session(engine) as db:
        job_id = ingested_channel_source(db, other).job.id
        db.commit()

    refused = _refused(
        engine,
        "UPDATE source_file_batch_files SET outcome = 'queued', job_id = :job "
        "WHERE receipt_id = :batch",
        {"job": job_id, "batch": batch_id},
    )

    assert refused[0] == "23514"
    pending = client.get(f"/api/source-file-batches/{batch_id}").json()
    assert [entry["status"] for entry in pending["files"]] == ["pending"]


def test_promotions_share_a_named_run_and_replay_only_its_confirmed_name(batching):
    client, engine = batching
    first = _staged(client, _readings(0.12), "controller.csv")
    other = _staged(client, OTHER_LAYOUT, "offline.csv")
    body = {"staged_file_id": first, "new_run_name": "Vessel 12", "timezone": "UTC"}
    headers = keyed({})
    created = client.post("/api/upload", data=body, headers=headers)
    assert created.status_code == 202, created.text
    run = created.json()["run_id"]
    with Session(engine) as db:
        assert db.get_one(Run, UUID(run)).name == "Vessel 12"
    assert client.post("/api/upload", data=body, headers=headers).json()["run_id"] == run
    changed = client.post(
        "/api/upload", data={**body, "new_run_name": "Vessel 13"}, headers=headers
    )
    assert changed.status_code == 409
    attached = client.post(
        "/api/upload",
        data={"staged_file_id": other, "run_id": run, "timezone": "UTC"},
        headers=keyed({}),
    )
    assert attached.json()["run_id"] == run


def test_only_failed_new_drop_runs_disappear_until_retried(batching):
    client, engine = batching
    failed = _staged(client, b"Time (h);pH\n0;7.0\n1;7.1\n", "invalid.csv")
    created = client.post(
        "/api/upload",
        data={"staged_file_id": failed, "new_run_name": "Pilot", "timezone": "UTC"},
        headers=keyed({}),
    )
    assert created.status_code == 202, created.text
    run = created.json()["run_id"]

    def listed():
        return {item["id"] for item in client.get("/api/runs").json()["runs"]}

    assert run in listed()
    _drain(engine, 1, refused=1)
    assert run not in listed()
    other = _staged(client, OTHER_LAYOUT, "valid.csv")
    attached = client.post(
        "/api/upload",
        data={"staged_file_id": other, "run_id": run, "timezone": "UTC"},
        headers=keyed({}),
    )
    assert attached.status_code == 202, attached.text
    _drain(engine, 1)
    assert run in listed()
