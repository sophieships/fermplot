"""A source profile is its workspace's alone, in the API and in the database (#2040)."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db.database import engine
from app.models.domain import (
    DataSource,
    Run,
    SourceProfile,
    SourceProfileRevision,
    Workspace,
)
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed
from tests.upload_fixtures import (
    OTHER_KEY,
    PLAIN_CSV,
    PROFILE_LAYOUT,
    _approved_revision,
    _decide,
    _profile,
    _propose,
    _staged,
    other_workspace,
    previewing as previewing,
    profiling as profiling,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

NOT_FOUND = (404, {"detail": {"code": "not_found"}})


def test_another_workspaces_profile_is_not_found_on_every_route(
    profiling, client, monkeypatch
):
    owner = profiling.session()
    example = _staged(client, owner, "reader.csv", PLAIN_CSV)
    approved_profile, approved = _approved_revision(client, owner, example)
    pending = _propose(client, owner, example, name="Second")
    assert pending.status_code == 201, pending.text
    profile_id = pending.json()["result"]["id"]
    revision = _profile(client, owner, profile_id)["revisions"][0]["id"]
    before = [_profile(client, owner, pid) for pid in (approved_profile, profile_id)]

    other_workspace()
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", sha256_hex(OTHER_KEY.encode()))
    stranger = {"X-Api-Key": OTHER_KEY}
    own = _staged(client, stranger, "own.csv", PLAIN_CSV)
    profile = f"/api/source-profiles/{profile_id}"
    hidden = [
        client.get(profile, headers=stranger),
        client.get(f"{profile}/revisions/{revision}", headers=stranger),
        client.post(
            f"{profile}/revisions",
            json={"source_file_id": own, "timezone": "UTC", "layout": PROFILE_LAYOUT},
            headers=keyed({**stranger, "If-Match": f'"source_profile:{profile_id}:1"'}),
        ),
        _decide(client, stranger, profile_id, revision, preview_digest="0" * 64,
                source_file_id=own),
        _decide(client, stranger, profile_id, revision, "reject"),
        client.post(f"{profile}/retire", headers=keyed(stranger)),
        client.post(
            "/api/upload",
            files={
                "timezone": (None, "UTC"),
                "staged_file_id": (None, own),
                "source_profile_revision_id": (None, approved),
            },
            headers=keyed(stranger),
        ),
    ]
    listed = client.get("/api/source-profiles", headers=stranger)

    assert [(row.status_code, row.json()) for row in hidden] == [NOT_FOUND] * len(hidden)
    assert (listed.status_code, listed.json()["items"]) == (200, [])
    owner = profiling.session()
    foreign_example = _decide(
        client, owner, profile_id, revision, preview_digest="0" * 64, source_file_id=own
    )
    assert (foreign_example.status_code, foreign_example.json()) == NOT_FOUND
    assert [_profile(client, owner, pid) for pid in (approved_profile, profile_id)] == before


def _refused(statement: str, constraint: str, **parameters) -> None:
    with Session(engine) as db, pytest.raises(DBAPIError) as raised:
        db.execute(text(statement), parameters)
        db.flush()
    assert raised.value.orig.diag.constraint_name == constraint


def test_another_workspaces_revision_and_batch_are_not_found_to_list_count_plan_or_ingest(
    profiling, client, monkeypatch
):
    owner = profiling.session()
    example = _staged(client, owner, "reader.csv", PLAIN_CSV)
    _, revision = _approved_revision(client, owner, example)

    def plan(headers, source_file_id):
        return client.post(
            "/api/source-file-batches",
            json={
                "source_profile_revision_id": revision,
                "rows": [{"source_file_id": source_file_id, "new_run_name": "Batch run"}],
            },
            headers=keyed(headers),
        )

    batch = plan(owner, example)
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["result"]["id"]

    other_workspace()
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", sha256_hex(OTHER_KEY.encode()))
    stranger = {"X-Api-Key": OTHER_KEY}
    own = _staged(client, stranger, "own.csv", PLAIN_CSV)
    hidden = [
        client.get(
            "/api/source-files", params={"source_profile_revision_id": revision}, headers=stranger
        ),
        client.get(
            "/api/source-files/count",
            params={"source_profile_revision_id": revision},
            headers=stranger,
        ),
        plan(stranger, own),
        client.get(f"/api/source-file-batches/{batch_id}", headers=stranger),
        client.post(f"/api/source-file-batches/{batch_id}/ingest", headers=stranger),
    ]

    assert [(row.status_code, row.json()) for row in hidden] == [NOT_FOUND] * len(hidden)
    owner = profiling.session()
    foreign_file = plan(owner, own)
    assert (foreign_file.status_code, foreign_file.json()) == NOT_FOUND
    read = client.get(f"/api/source-file-batches/{batch_id}", headers=owner)
    assert [entry["status"] for entry in read.json()["files"]] == ["pending"]

def test_the_database_refuses_a_change_to_a_decided_revision_and_any_foreign_lineage(
    requires_postgres,
):
    with Session(engine) as db:
        db.add(Workspace(id=INGEST_WORKSPACE_ID, slug="profiles-owner", name="Profiles Owner"))
        db.flush()
        profile = SourceProfile(
            workspace_id=INGEST_WORKSPACE_ID, name="Reader", created_by="user:a@b.c"
        )
        db.add(profile)
        db.flush()
        revision = SourceProfileRevision(
            workspace_id=INGEST_WORKSPACE_ID,
            profile_id=profile.id,
            revision_number=1,
            body='{"layout":{}}',
            proposed_by="user:a@b.c",
            example_sha256="a" * 64,
            preview_digest="b" * 64,
        )
        db.add(revision)
        db.flush()
        revision.state = "approved"
        revision.decided_by = "user:a@b.c"
        revision.decided_at = datetime.now(timezone.utc)
        revision.approved_preview_digest = "b" * 64
        db.commit()
        profile_id, revision_id = profile.id, revision.id
    other = other_workspace()
    with Session(engine) as db:
        run = Run(workspace_id=other, name="Other run", status="completed")
        db.add(run)
        db.commit()
        other_run = run.id

    frozen = "source_profile_revision_immutable"
    _refused("UPDATE source_profile_revisions SET body = :body WHERE id = :id",
             frozen, id=revision_id, body='{"layout":{"a":1}}')
    _refused("UPDATE source_profile_revisions SET state = 'rejected', approved_preview_digest = "
             "NULL WHERE id = :id", frozen, id=revision_id)
    _refused("DELETE FROM source_profile_revisions WHERE id = :id", frozen, id=revision_id)
    _refused("UPDATE source_profiles SET name = 'Renamed', record_revision = record_revision + 1"
             " WHERE id = :id", "source_profile_frozen", id=profile_id)
    _refused("DELETE FROM source_profiles WHERE id = :id", "source_profile_frozen", id=profile_id)
    _refused(
        "INSERT INTO source_profile_revisions (workspace_id, profile_id, revision_number, body,"
        " proposed_by, example_sha256) VALUES (:other, :profile, 2, '{\"layout\":{}}', 'x', :sha)",
        "fk_source_profile_revisions_profile_owner",
        other=other, profile=profile_id, sha="a" * 64,
    )
    _refused(
        "INSERT INTO source_profile_revisions (workspace_id, profile_id, revision_number, body,"
        " proposed_by, example_sha256, state, decided_by, decided_at, approved_preview_digest)"
        " VALUES (:workspace, :profile, 2, '{\"layout\":{}}', 'x', :sha, 'approved', 'x',"
        " now(), :sha)",
        frozen, workspace=INGEST_WORKSPACE_ID, profile=profile_id, sha="a" * 64,
    )
    with Session(engine) as db, pytest.raises(DBAPIError) as raised:
        db.add(
            DataSource(
                id=uuid4(), workspace_id=other, run_id=other_run, source_kind="timeseries",
                source_type="csv_upload", source_profile_revision_id=revision_id,
                channel_rules_revision_id=revision_id,
            )
        )
        db.flush()
    assert raised.value.orig.diag.constraint_name == "fk_data_sources_source_profile_revision"
    with Session(engine) as db:
        db.execute(
            text("UPDATE source_profiles SET retired_at = now(),"
                 " record_revision = record_revision + 1 WHERE id = :id"),
            {"id": profile_id},
        )
        db.commit()
    _refused(
        "INSERT INTO source_profile_revisions (workspace_id, profile_id, revision_number, body,"
        " proposed_by, example_sha256) VALUES (:workspace, :profile, 2, '{\"layout\":{}}', 'x',"
        " :sha)",
        frozen, workspace=INGEST_WORKSPACE_ID, profile=profile_id, sha="a" * 64,
    )
