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
from tests.upload_fixtures import (
    PLAIN_CSV,
    _stage,
    _staged_reservation,
    _stored_files,
    _upload_capacity,
)
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed, prepare_ingest_env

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


def test_a_staged_file_in_another_workspace_is_not_found_to_inspect_preview_or_list(
    two_workspaces, client
):
    acting_as, owner_key, _, _ = two_workspaces
    staged = _stage(client, acting_as(owner_key))
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]
    layout = document(["Time (h)", "OD 600"], [HOURS, value()])

    stranger = acting_as(OTHER_KEY)
    inspected = client.get(f"/api/source-files/{staged_id}/inspection", headers=stranger)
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
    owner = acting_as(owner_key)
    own_preview = client.post(
        f"/api/source-files/{staged_id}/preview", json={"layout_profile": layout}, headers=owner
    )

    assert (inspected.status_code, inspected.json()) == NOT_FOUND
    assert (previewed.status_code, previewed.json()) == NOT_FOUND
    assert (listed.status_code, listed.json()) == NOT_FOUND
    assert own_preview.status_code == 200, own_preview.text
    assert [series["record_count"] for series in own_preview.json()["series"]] == [2]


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

    with pytest.raises(IntegrityError) as refused, Session(engine) as db:
        db.add(staged(other))
        db.commit()
    with Session(engine) as db:
        db.add(staged(INGEST_WORKSPACE_ID))
        db.commit()

    assert refused.value.orig.sqlstate == "23503"
