"""A staged source file is its workspace's alone, in the API and in the database (#2035)."""

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import (
    Role,
    Run,
    ServicePrincipal,
    StagedSourceFile,
    Workspace,
    WorkspaceMembership,
)
from app.services.retained_storage import reserve_retained_upload
from tests.layout_profile_fixtures import HOURS, document, value
from tests.source_file_split_fixtures import _plate, _split, _staged
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed, prepare_ingest_env
from tests.upload_fixtures import (
    PLAIN_CSV,
    _stage,
    _staged_reservation,
    _stored_files,
    _upload_capacity,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

OTHER_KEY = "staged-source-other-workspace-key"
NOT_FOUND = (404, {"detail": {"code": "not_found"}})


@pytest.fixture
def two_workspaces(requires_postgres, monkeypatch, tmp_path):
    owner_key = prepare_ingest_env(monkeypatch, tmp_path)
    _upload_capacity(engine, tmp_path)
    other = uuid4()
    with Session(engine) as db:
        db.add(Workspace(id=other, slug="staged-other", name="Staged Other"))
        principal = ServicePrincipal(
            id=uuid4(),
            name="staged-other",
            api_key_hash=hashlib.sha256(OTHER_KEY.encode()).hexdigest(),
        )
        db.add(principal)
        db.flush()
        db.add(
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=other,
                role_id=db.query(Role.id).filter(Role.name == "technician").scalar(),
                service_principal_id=principal.id,
            )
        )
        run = Run(workspace_id=other, name="Other run", status="completed", timezone="UTC")
        db.add(run)
        db.commit()
        other_run = str(run.id)

    def acting_as(key: str) -> dict[str, str]:
        monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(key.encode()).hexdigest())
        return {"X-Api-Key": key}

    return acting_as, owner_key, other, other_run


def test_a_staged_file_in_another_workspace_is_not_found_to_read_promote_or_delete(
    two_workspaces, client, tmp_path
):
    acting_as, owner_key, _, other_run = two_workspaces
    staged = _stage(client, acting_as(owner_key))
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]

    stranger = acting_as(OTHER_KEY)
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
    owner_view = client.get("/api/source-files", headers=acting_as(owner_key)).json()["items"]
    assert [item["id"] for item in owner_view] == [staged_id]


def test_a_staged_file_in_another_workspace_is_not_found_to_inspect_preview_or_list_keys(
    two_workspaces, client, ambr_station_zip
):
    acting_as, owner_key, _, _ = two_workspaces
    staged = _stage(client, acting_as(owner_key))
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]
    layout = document(["Time (h)", "OD 600"], [HOURS, value()])
    station = _stage(
        client,
        acting_as(owner_key),
        content=ambr_station_zip().read_bytes(),
        filename="station.zip",
        media="application/zip",
    )
    assert station.status_code == 201, station.text
    channels_path = f"/api/source-files/{station.json()['result']['id']}/ambr-channels"

    stranger = acting_as(OTHER_KEY)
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
    owner = acting_as(owner_key)
    own_preview = client.post(
        f"/api/source-files/{staged_id}/preview", json={"layout_profile": layout}, headers=owner
    )

    assert (inspected.status_code, inspected.json()) == NOT_FOUND
    assert (channels.status_code, channels.json()) == NOT_FOUND
    assert (previewed.status_code, previewed.json()) == NOT_FOUND
    assert (listed.status_code, listed.json()) == NOT_FOUND
    assert (keys.status_code, keys.json()) == NOT_FOUND
    assert own_preview.status_code == 200, own_preview.text
    assert client.get(channels_path, headers=owner).status_code == 200
    assert [series["record_count"] for series in own_preview.json()["series"]] == [2]


def test_another_workspaces_staged_file_run_unit_and_split_are_not_found_to_a_split(
    two_workspaces, client, tmp_path
):
    acting_as, owner_key, _, other_run = two_workspaces
    plate = b"Time (h),Well,OD 600\n0,A01,0.1\n0,A02,0.2\n"
    staged = _stage(client, acting_as(owner_key), content=plate)
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]
    layout = document(["Time (h)", "Well", "OD 600"], [HOURS, {"role": "series_key"}, value()])

    def split(headers, rows):
        return client.post(
            f"/api/source-files/{staged_id}/split",
            json={"layout_profile": layout, "timezone": "UTC", "rows": rows},
            headers=keyed(headers),
        )

    taken = split(acting_as(OTHER_KEY), [{"series": "A01", "run_id": other_run}])
    owner = acting_as(owner_key)
    foreign_run = split(owner, [{"series": "A01", "run_id": other_run}])
    foreign_unit = split(
        owner,
        [
            {
                "series": "A01",
                "destination": {"experiment_id": str(uuid4()), "unit_id": str(uuid4())},
            }
        ],
    )
    own = split(owner, [{"series": "A02", "new_run_name": "Owner A02"}])
    assert own.status_code == 202, own.text
    split_id = own.json()["result"]["id"]
    owner_read = client.get(f"/api/source-file-splits/{split_id}", headers=owner)
    stranger_read = client.get(f"/api/source-file-splits/{split_id}", headers=acting_as(OTHER_KEY))

    for refused in (taken, foreign_run, foreign_unit, stranger_read):
        assert (refused.status_code, refused.json()) == NOT_FOUND
    assert owner_read.status_code == 200, owner_read.text
    assert [entry["series"] for entry in owner_read.json()["series"]] == ["A02"]


def test_a_split_refuses_only_a_matching_source_in_its_own_workspace(two_workspaces, client):
    acting_as, owner_key, _, other_run = two_workspaces
    content = _plate(["A01", "A02"])
    other = acting_as(OTHER_KEY)
    foreign_file = _staged(client, content, headers=other, filename="foreign.csv")
    foreign = _split(client, foreign_file, [{"series": "A01", "run_id": other_run}], headers=other)
    assert foreign.status_code == 202, foreign.text

    owner = acting_as(owner_key)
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
