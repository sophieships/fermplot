"""Planning where each of many staged files of one approved layout goes (#2046)."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import CommandReceipt, Experiment, Run, SourceFileBatchFile
from tests.delegated_fixtures import _bearer, _mint, delegated as delegated
from tests.planning_fixtures import _design_seed, planning as planning
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _stage, _upload_capacity

pytestmark = pytest.mark.integration

OTHER_LAYOUT = b"Time (h),pH\n0,7.0\n1,7.1\n"


@pytest.fixture
def batching(planning, monkeypatch, tmp_path):
    client, engine, _ = planning
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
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


def _run(engine, name: str) -> str:
    with Session(engine) as db:
        run = Run(workspace_id=DEVELOPMENT_SANDBOX_ID, name=name, status="completed", timezone="UTC")
        db.add(run)
        db.commit()
        return str(run.id)


def _upload_receipts(engine) -> int:
    with Session(engine) as db:
        return db.scalar(
            select(func.count())
            .select_from(CommandReceipt)
            .where(CommandReceipt.operation == "uploads.create")
        )


def test_a_batch_records_each_files_place_and_skips_a_duplicate(batching):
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
        revision = db.get(Experiment, UUID(experiment_id)).record_revision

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
    assert _plan(client, revision_id, rows, key="batch-once", etags={experiment_id: etag}).json()[
        "result"
    ]["id"] == batch_id
    assert _upload_receipts(engine) == 0

    planned = client.get(f"/api/source-file-batches/{batch_id}").json()
    assert [entry["status"] for entry in planned["files"]] == ["pending"] * 4 + ["skipped"]
    assert planned["files"][1]["new_run_name"] == "Vessel 2"
    assert planned["files"][2]["destination"] == unit
    assert planned["reasons"] == [{"status": "skipped", "code": "duplicate_staged", "count": 1}]
    with Session(engine) as db:
        assert db.get(Experiment, UUID(experiment_id)).record_revision == revision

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


def test_the_batch_routes_are_denied_to_a_delegated_credential(delegated):
    client, _ = delegated
    secret, _ = _mint(client)
    headers = _bearer(secret)
    batch = uuid4()

    for method, path, body in (
        ("POST", "/api/source-file-batches", {"source_profile_revision_id": str(batch), "rows": []}),
        ("GET", f"/api/source-file-batches/{batch}", None),
    ):
        denied = client.request(
            method,
            path,
            headers={**headers, "Content-Type": "application/json", "Idempotency-Key": "k"},
            content=None if body is None else json.dumps(body),
        )
        assert denied.status_code == 403, path
        assert denied.json()["detail"] == {"code": "delegated_route_denied"}, path
