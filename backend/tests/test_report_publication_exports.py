"""Stored report publications export through workers and private downloads."""

import hashlib
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import ReportExportFile, Run
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.publication_manifests import load_publication_manifest
from app.workers.export_control import load_manifest

from tests.export_control_fixtures import _attach, _claim
from tests.report_export_fixtures import register_worker
from tests.artifact_fixtures import series_study as series_study, artifact_study as artifact_study
from tests.report_publication_fixtures import _document, _place, _published, study as study

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("archived_source", [False, True])
def test_stored_publication_exports_through_worker_and_download(study, archived_source):
    items = _document(study)
    _place(study, items)
    publication_id = UUID(_published(study, items).json()["result"]["id"])
    detail = study.client.get(f"/api/report-publications/{publication_id}")
    etag = detail.headers["ETag"]
    assert etag == f'"report_publication:{publication_id}:1"'
    if archived_source:
        with Session(study.engine) as db:
            db.get_one(Run, study.run_ids[0]).status = "archived"
            db.commit()
        archived = study.client.get(f"/api/report-publications/{publication_id}")
        assert archived.headers["ETag"] == etag
        assert archived.json()["publication"]["source_status"]["source_state"] == "unavailable"
        assert archived.json()["manifest"] == detail.json()["manifest"]
    register_worker(study.engine)
    queued = study.client.post(
        f"/api/report-publications/{publication_id}/exports",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
        json={"format": "html"},
    )
    assert queued.status_code == 202, queued.text
    export_id = UUID(queued.json()["result"]["id"])
    content = b"<!doctype html><p>Test-supplied worker output</p>"
    with Session(study.engine) as db:
        claim = _claim(db)
        assert claim.request_id == export_id
        manifest = load_manifest(db, claim)
        assert manifest.model_dump(mode="json") == detail.json()["manifest"]
        file_id = _attach(db, claim, manifest, content=content)
        assert bytes(db.get_one(ReportExportFile, file_id).content) == content
    status = study.client.get(f"/api/report-exports/{export_id}")
    assert status.json()["state"] == "succeeded"
    assert status.json()["output"]["sha256"] == hashlib.sha256(content).hexdigest()
    first = study.client.get(f"/api/report-exports/{export_id}/content")
    second = study.client.get(f"/api/report-exports/{export_id}/content")
    assert first.status_code == second.status_code == 200
    assert first.content == second.content == content
    assert first.headers["Content-Type"] == "text/html; charset=utf-8"
    assert first.headers["ETag"] == f'"{hashlib.sha256(content).hexdigest()}"'


def test_stored_export_loader_hides_foreign_and_missing_publications(study, api_client):
    items = _document(study)
    _place(study, items)
    publication_id = UUID(_published(study, items).json()["result"]["id"])
    with Session(study.engine) as db:
        assert load_publication_manifest(db, COMPANY_HISTORY_ID, publication_id) is None
        assert load_publication_manifest(db, DEVELOPMENT_SANDBOX_ID, uuid4()) is None
        assert load_publication_manifest(db, DEVELOPMENT_SANDBOX_ID, publication_id) is not None
    missing = study.client.post(
        f"/api/report-publications/{uuid4()}/exports",
        headers={"Idempotency-Key": str(uuid4())},
        json={"format": "html"},
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "not_found"
    assert "etag" not in missing.json()["detail"]
    company_actor = Principal(
        id=COMPANY_SCIENTIST_USER_ID,
        display_name="Company scientist",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=COMPANY_HISTORY_ID, slug="company-history", name="Company", role="scientist"
        ),
    )
    api_client(principal=company_actor, client=study.client)
    foreign = study.client.post(
        f"/api/report-publications/{publication_id}/exports",
        headers={"Idempotency-Key": str(uuid4())},
        json={"format": "html"},
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"]["code"] == "not_found"
    assert "etag" not in foreign.json()["detail"]
