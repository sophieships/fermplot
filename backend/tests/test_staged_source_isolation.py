"""A staged source file is its workspace's alone, in the API and in the database (#2035)."""

from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    IngestionUploadDestination,
    Job,
    Run,
    SourcePreviewJob,
    StagedSourceFile,
)
from app.services.retained_storage import reserve_retained_upload
from app.services.scientific_admission import expire_preparations
from app.workers import job_queue
from app.workers.job_loop import KindLoop
from app.workers.job_threads import start_job_threads
from app.workers.source_preview import SOURCE_PREVIEW_KIND
from tests.factories.access_requests import commit_workspace
from tests.factories.users import commit_membership, commit_user, session_authorization
from tests.layout_profile_fixtures import HOURS, document, value
from tests.response_fixtures import wait_until
from tests.source_file_split_fixtures import _counts, _plate, _split, _staged
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed, prepare_ingest_env
from tests.upload_fixtures import (
    PLAIN_CSV,
    _plain_upload,
    _stage,
    _staged_reservation,
    _stored_files,
    _upload_capacity,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

NOT_FOUND = (404, {"detail": {"code": "not_found"}})


@pytest.fixture
def two_workspaces(requires_postgres, monkeypatch, tmp_path):
    owner_key = prepare_ingest_env(monkeypatch, tmp_path)
    _upload_capacity(engine, tmp_path)
    other = commit_workspace("staged-other", "Staged Other")
    user = commit_user("staged-other@example.test")
    commit_membership(user, other, "technician")
    stranger = {"Authorization": session_authorization(user)}
    with Session(engine) as db:
        run = Run(workspace_id=other, name="Other run", status="completed", timezone="UTC")
        db.add(run)
        db.commit()
        other_run = str(run.id)
    return {"Authorization": owner_key}, stranger, other, other_run


def _planned_unit(workspace_id) -> dict[str, str]:
    with Session(engine) as db:
        experiment = Experiment(workspace_id=workspace_id, name="Planned study")
        db.add(experiment)
        db.flush()
        unit = ExperimentDesignUnit(
            workspace_id=workspace_id,
            experiment_id=experiment.id,
            position=1,
            sample_role="control",
        )
        db.add(unit)
        db.commit()
        return {"experiment_id": str(experiment.id), "unit_id": str(unit.id)}


def test_a_staged_file_in_another_workspace_is_not_found_to_read_promote_or_delete(
    two_workspaces, client, tmp_path
):
    owner, stranger, _, other_run = two_workspaces
    staged = _stage(client, owner)
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]

    read = client.get(f"/api/source-files/{staged_id}", headers=stranger)
    listed = client.get("/api/source-files", headers=stranger)
    promoted = client.post(
        "/api/upload",
        files={
            "run_id": (None, other_run),
            "timezone": (None, "UTC"),
            "staged_file_id": (None, staged_id),
        },
        headers=keyed(stranger),
    )
    deleted = client.delete(f"/api/source-files/{staged_id}", headers=keyed(stranger))

    assert (read.status_code, read.json()) == NOT_FOUND
    assert (listed.status_code, listed.json()["items"]) == (200, [])
    assert (promoted.status_code, promoted.json()) == NOT_FOUND
    assert (deleted.status_code, deleted.json()) == NOT_FOUND
    assert _stored_files(tmp_path) == [f"{staged_id}_staged"]
    assert _staged_reservation(engine, staged_id) == ("active", len(PLAIN_CSV), len(PLAIN_CSV))
    own = _stage(client, stranger, filename="own.csv")
    assert own.status_code == 201, own.text
    owner_view = client.get("/api/source-files", headers=owner).json()["items"]
    assert [item["id"] for item in owner_view] == [staged_id]


def test_a_staged_file_in_another_workspace_is_not_found_to_inspect_preview_or_list_keys(
    two_workspaces, client, ambr_station_zip
):
    owner, stranger, _, _ = two_workspaces
    staged = _stage(client, owner)
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]
    layout = document(["Time (h)", "OD 600"], [HOURS, value()])
    station = _stage(
        client,
        owner,
        content=ambr_station_zip().read_bytes(),
        filename="station.zip",
        media="application/zip",
    )
    assert station.status_code == 201, station.text
    channels_path = f"/api/source-files/{station.json()['result']['id']}/ambr-channels"

    inspected = client.get(f"/api/source-files/{staged_id}/inspection", headers=stranger)
    channels = client.get(channels_path, headers=stranger)
    previewed = client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": layout},
        headers=stranger,
    )
    listed = client.post(
        f"/api/source-files/{staged_id}/series",
        json={"layout_profile": document(["Time (h)", "Well"], [HOURS, {"role": "series_key"}])},
        headers=stranger,
    )
    keys = client.get(
        f"/api/source-files/{staged_id}/assay-reader-keys",
        params={"reader": "cedex_bio_ht"},
        headers=stranger,
    )
    queued = client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": layout},
        headers={**owner, "Prefer": "respond-async"},
    )
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]
    path = f"/api/source-files/{staged_id}/jobs/{job_id}"
    for response in (client.get(path, headers=stranger), client.delete(path, headers=stranger)):
        assert (response.status_code, response.json()) == NOT_FOUND
    assert KindLoop(engine, SOURCE_PREVIEW_KIND).run_once()
    hidden = client.get(path, headers=stranger)
    assert (hidden.status_code, hidden.json()) == NOT_FOUND
    own_preview = client.get(path, headers=owner)

    assert (inspected.status_code, inspected.json()) == NOT_FOUND
    assert (channels.status_code, channels.json()) == NOT_FOUND
    assert (previewed.status_code, previewed.json()) == NOT_FOUND
    assert (listed.status_code, listed.json()) == NOT_FOUND
    assert (keys.status_code, keys.json()) == NOT_FOUND
    assert own_preview.status_code == 200, own_preview.text
    assert client.get(channels_path, headers=owner).status_code == 200
    assert [series["record_count"] for series in own_preview.json()["series"]] == [2]

    removed = client.delete(f"/api/source-files/{staged_id}", headers=keyed(owner))
    assert removed.is_success
    with Session(engine) as db:
        assert db.get(SourcePreviewJob, UUID(job_id)) is None
        expire_preparations(db)
        assert db.get(Job, UUID(job_id)) is None


@pytest.mark.parametrize("running", [False, True])
def test_cancelled_inspection_cannot_publish(two_workspaces, client, running):
    owner, _, _, _ = two_workspaces
    staged_id = _stage(client, owner).json()["result"]["id"]
    base = f"/api/source-files/{staged_id}"
    queued = client.get(f"{base}/inspection", headers={**owner, "Prefer": "respond-async"})
    job = f"{base}/jobs/{queued.json()['job_id']}"
    loop = KindLoop(engine, SOURCE_PREVIEW_KIND)
    claim = None
    if running:
        claim = job_queue.transact(
            engine, lambda db: job_queue.claim(db, SOURCE_PREVIEW_KIND, owner="testing")
        )
        assert claim is not None
        assert client.get(job, headers=owner).json()["state"] == "running"
    assert client.delete(job, headers=owner).status_code == 204
    if claim:
        loop.run_claim(claim)
    assert not loop.run_once()
    assert client.get(job, headers=owner).json() == {"detail": {"code": "source_preview_cancelled"}}


def test_another_workspaces_staged_file_run_unit_and_split_are_not_found_to_a_split(
    two_workspaces, client, tmp_path, source_preview_worker
):
    owner, stranger, other, other_run = two_workspaces
    planned, other_planned = _planned_unit(INGEST_WORKSPACE_ID), _planned_unit(other)
    plate = b"Time (h),Well,OD 600\n0,A01,0.1\n0,A02,0.2\n"
    staged = _stage(client, owner, content=plate)
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]
    layout = document(["Time (h)", "Well", "OD 600"], [HOURS, {"role": "series_key"}, value()])

    def study(headers, destination):
        response = client.get(f"/api/experiments/{destination['experiment_id']}", headers=headers)
        assert response.status_code == 200, response.text
        return response.headers["ETag"], response.json()

    other_study = study(stranger, other_planned)
    etags = {
        planned["experiment_id"]: study(owner, planned)[0],
        other_planned["experiment_id"]: other_study[0],
    }

    def split(headers, rows):
        named = {row["destination"]["experiment_id"] for row in rows if "destination" in row}
        return client.post(
            f"/api/source-files/{staged_id}/split",
            json={
                "layout_profile": layout,
                "timezone": "UTC",
                "rows": rows,
                "experiment_etags": {key: etags[key] for key in named},
            },
            headers=keyed(headers),
        )

    before = _counts(engine)
    taken = split(stranger, [{"series": "A01", "run_id": other_run}])
    foreign_run = split(owner, [{"series": "A01", "run_id": other_run}])
    foreign_unit = split(owner, [{"series": "A01", "destination": other_planned}])
    after_refusals = _counts(engine)
    own = split(
        owner,
        [
            {"series": "A01", "destination": planned},
            {"series": "A02", "new_run_name": "Owner A02"},
        ],
    )
    assert own.status_code == 202, own.text
    split_id = own.json()["result"]["id"]
    owner_read = client.get(f"/api/source-file-splits/{split_id}", headers=owner)
    stranger_read = client.get(f"/api/source-file-splits/{split_id}", headers=stranger)

    for refused in (taken, foreign_run, foreign_unit, stranger_read):
        assert (refused.status_code, refused.json()) == NOT_FOUND
    assert after_refusals == before
    assert study(stranger, other_planned) == other_study
    with Session(engine) as db:
        intents = db.scalars(select(IngestionUploadDestination)).all()
        assert [(row.workspace_id, str(row.unit_id)) for row in intents] == [
            (INGEST_WORKSPACE_ID, planned["unit_id"])
        ]
        unit = db.get_one(ExperimentDesignUnit, UUID(other_planned["unit_id"]))
        assert (unit.workspace_id, unit.current_run_id) == (other, None)
    assert owner_read.status_code == 200, owner_read.text
    assert [(entry["series"], entry["destination"]) for entry in owner_read.json()["series"]] == [
        ("A01", planned),
        ("A02", None),
    ]


def test_a_split_refuses_only_a_matching_source_in_its_own_workspace(
    two_workspaces, client, source_preview_worker
):
    owner, stranger, _, other_run = two_workspaces
    content = _plate(["A01", "A02"])
    other = stranger
    foreign_file = _staged(client, content, headers=other, filename="foreign.csv")
    foreign = _split(client, foreign_file, [{"series": "A01", "run_id": other_run}], headers=other)
    assert foreign.status_code == 202, foreign.text

    local_file = _staged(client, content, headers=owner, filename="local.csv")
    copied_file = _staged(client, content, headers=owner, filename="copy.csv")
    own = _split(
        client, local_file, [{"series": "A01", "new_run_name": "Owner A01"}], headers=owner
    )
    assert own.status_code == 202, own.text
    refused = _split(
        client, copied_file, [{"series": "A02", "new_run_name": "Copy A02"}], headers=owner
    )
    assert refused.status_code == 409, refused.text
    source = refused.json()["detail"]["ingested_source"]
    assert source["name"] == "local.csv"
    assert source["run_id"] != other_run


def test_the_database_refuses_a_staged_file_charged_to_another_workspace(two_workspaces, tmp_path):
    _, _, other, _ = two_workspaces
    reservation = reserve_retained_upload(
        engine,
        workspace_id=INGEST_WORKSPACE_ID,
        request_id=uuid4(),
        max_bytes=len(PLAIN_CSV),
        storage_root=tmp_path,
    )

    def staged(workspace_id):
        return StagedSourceFile(
            id=uuid4(),
            workspace_id=workspace_id,
            reservation_id=reservation,
            original_name="borrowed.csv",
            file_path=f"{uuid4()}_staged",
            size_bytes=len(PLAIN_CSV),
            sha256="0" * 64,
            media_type="text/csv",
            staged_by="tester",
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        )

    with Session(engine) as db:
        db.add(staged(other))
        with pytest.raises(IntegrityError) as refused:
            db.flush()
    with Session(engine) as db:
        db.add(staged(INGEST_WORKSPACE_ID))
        db.commit()

    assert refused.value.orig.sqlstate == "23503"


def test_a_new_table_supersedes_the_pending_inspection_and_an_identical_retry_rejoins_it(
    two_workspaces, client
):
    owner, _, _, _ = two_workspaces
    staged = _stage(client, owner).json()["result"]["id"]
    base = f"/api/source-files/{staged}"
    headers = {**owner, "Prefer": "respond-async"}
    first = client.get(f"{base}/inspection", headers=headers).json()["job_id"]
    changed = client.get(f"{base}/inspection?header_row=1", headers=headers).json()["job_id"]
    retry = client.get(f"{base}/inspection?header_row=1", headers=headers).json()["job_id"]
    assert changed == retry
    assert (
        client.get(f"{base}/jobs/{first}", headers=owner).json()["detail"]["code"]
        == "source_preview_cancelled"
    )
    assert KindLoop(engine, SOURCE_PREVIEW_KIND).run_once()
    assert client.get(f"{base}/jobs/{changed}", headers=owner).status_code == 200


def test_a_small_import_finishes_during_another_labs_cancellable_read(two_workspaces, client):
    owner, other, _, _ = two_workspaces
    data = b"Time (min),pH\n" + b"10,7.0\n" * 1_500_000
    file_id = _stage(client, owner, content=data).json()["result"]["id"]
    base = f"/api/source-files/{file_id}"
    queued = client.get(f"{base}/inspection", headers={**owner, "Prefer": "respond-async"})
    review = UUID(queued.json()["job_id"])

    def state(job_id):
        with Session(engine) as db:
            return db.get_one(Job, job_id).state

    stop = Event()
    threads, engines = start_job_threads(stop, recompute_engine=engine)
    try:
        wait_until(lambda: state(review) == "running")
        uploaded = _plain_upload(client, headers=keyed(other))
        assert uploaded.status_code == 202, uploaded.text
        imported = UUID(uploaded.json()["job_id"])
        wait_until(lambda: state(imported) == "succeeded")
        assert state(review) == "running"
        assert client.delete(f"{base}/jobs/{review}", headers=owner).status_code == 204
        wait_until(lambda: state(review) == "cancelled")
        with Session(engine) as db:
            assert db.get_one(SourcePreviewJob, review).result is None
    finally:
        stop.set()
        for thread in threads:
            thread.join(30)
        for control in engines:
            control.dispose()
