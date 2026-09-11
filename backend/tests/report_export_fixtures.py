"""Shared report export fixtures for integration suites."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    Board,
    CommandReceipt,
    ReportExportWorker,
    ReportPublication,
    Role,
    User,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.report_publication import manifest_digest
from app.services.artifact_canonical import canonical_bytes
from tests.report_fixtures import build_manifest

PROFILE = "publication-v1"


BUILD = "b" * 64


NOW = datetime.now(timezone.utc)


class Exports:
    def __init__(self, client, engine, manifest, technician, viewer, database_url):
        self.client = client
        self.engine = engine
        self.manifest = manifest
        self.technician = technician
        self.viewer = viewer
        self.actor = technician
        self.database_url = database_url

    def publish(self, manifest):
        with Session(self.engine) as db:
            edition = db.query(ReportPublication).filter_by(board_id=manifest.board_id).count() + 1
            manifest = manifest.model_copy(update={"publication_id": uuid4(), "edition": edition})
            if db.get(Board, manifest.board_id) is None:
                db.add(
                    Board(
                        id=manifest.board_id,
                        workspace_id=manifest.workspace_id,
                        title=manifest.title,
                        mode="document",
                        state="active",
                        record_revision=manifest.board_revision,
                        item_count=0,
                        principal_id=self.technician.id,
                        principal_type="user",
                        actor_name="Developer",
                        credential_kind="development",
                    )
                )
                db.flush()
            receipt_id = uuid4()
            digest = manifest_digest(manifest)
            db.add(
                CommandReceipt(
                    id=receipt_id,
                    workspace_id=manifest.workspace_id,
                    principal_id=self.technician.id,
                    principal_type="user",
                    operation="reports.publish",
                    idempotency_key=str(uuid4()),
                    request_hash=digest,
                    status_code=201,
                    result_kind="report_publication",
                    result_id=manifest.publication_id,
                    result_record_revision=1,
                )
            )
            document = manifest.model_dump(mode="json")
            db.add(
                ReportPublication(
                    id=manifest.publication_id,
                    workspace_id=manifest.workspace_id,
                    board_id=manifest.board_id,
                    board_revision=manifest.board_revision,
                    edition_number=manifest.edition,
                    title=manifest.title,
                    mode="document",
                    item_count=manifest.counts.items,
                    chart_panel_count=manifest.counts.chart_panels,
                    retained_point_count=manifest.counts.retained_points,
                    catalogue_epoch=int(manifest.evidence.catalogue_epoch),
                    manifest=document,
                    manifest_bytes=len(canonical_bytes(document)),
                    manifest_hash=digest,
                    renderer_profile=manifest.renderer_profile,
                    acknowledged_narrative=True,
                    acknowledged_sources=True,
                    acknowledged_warnings=True,
                    acknowledged_pins=True,
                    principal_id=self.technician.id,
                    principal_type="user",
                    actor_name="Developer",
                    credential_kind="development",
                    receipt_id=receipt_id,
                    published_at=manifest.published_at,
                )
            )
            db.commit()
            return manifest

    def act_as(self, principal: Principal) -> None:
        self.actor = principal

    def request(self, publication_id=None, *, key=None, body=None, headers=None):
        publication_id = publication_id or self.manifest.publication_id
        return self.client.post(
            f"/api/report-publications/{publication_id}/exports",
            json=body or {"format": "pdf"},
            headers={
                "Idempotency-Key": key or f"export-{uuid4()}",
                **(
                    {"If-Match": f'"report_publication:{publication_id}:1"'}
                    if headers is None
                    else headers
                ),
            },
        )


def register_worker(engine, *, profile=PROFILE, age_seconds=0.0) -> None:
    moment = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    with Session(engine) as db:
        db.add(
            ReportExportWorker(
                service_instance_id=uuid4(),
                renderer_profile=profile,
                renderer_build=BUILD,
                host_boot_id=uuid4(),
                pid_namespace_inode=4026531836,
                pid=4242,
                sandbox="namespace",
                started_at=moment - timedelta(seconds=1),
                heartbeat_at=moment,
            )
        )
        db.commit()


@pytest.fixture
def exports(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    monkeypatch.setattr(capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"reports"}))
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "500")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "5000")
    engine = create_engine(guarded_database.database_url)
    manifest = build_manifest()
    with Session(engine) as db:
        seed_development(db)
        viewer_user = User(email="viewer@example.test", display_name="Viewer")
        db.add(viewer_user)
        db.flush()
        db.add(
            WorkspaceMembership(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                user_id=viewer_user.id,
                role_id=db.scalar(select(Role.id).where(Role.name == "viewer")),
            )
        )
        db.commit()
        viewer_id = viewer_user.id
    sandbox = dict(id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox")
    technician = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(**sandbox, role="scientist"),
    )
    viewer = Principal(
        id=viewer_id,
        display_name="Viewer",
        principal_type="user",
        roles=["viewer"],
        active_workspace=WorkspaceAccess(**sandbox, role="viewer"),
    )
    state = None
    app.dependency_overrides[require_auth] = lambda: state.actor
    try:
        with TestClient(app) as client:
            state = Exports(
                client, engine, manifest, technician, viewer,
                guarded_database.database_url,
            )
            state.manifest = state.publish(manifest)
            yield state
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
