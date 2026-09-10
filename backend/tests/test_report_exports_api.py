"""Export commands, availability, authorization and byte-identical downloads over HTTP."""

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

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
    AuditLog,
    Board,
    CommandReceipt,
    ReportExportFile,
    ReportExportRequest,
    ReportExportWorker,
    ReportPublication,
    Role,
    ServicePrincipal,
    User,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.report_publication import manifest_digest
from app.services import report_exports
from app.services.artifact_canonical import canonical_bytes
from tests.report_fixtures import build_manifest

pytestmark = pytest.mark.integration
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


def _attach_file(exports, export_id: UUID, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    with Session(exports.engine) as db:
        request = db.get_one(ReportExportRequest, export_id)
        attempt_id = uuid4()
        db.execute(
            ReportExportRequest.__table__.update()
            .where(ReportExportRequest.id == export_id)
            .values(state="running", attempt_count=1, control_revision=2)
        )
        from app.models.domain import ReportExportAttempt

        db.add(
            ReportExportAttempt(
                id=attempt_id,
                workspace_id=request.workspace_id,
                request_id=export_id,
                attempt_number=1,
                token=uuid4(),
                renderer_build=BUILD,
                service_instance_id=uuid4(),
                host_boot_id=uuid4(),
                pid_namespace_inode=4026531836,
                supervisor_pid=1,
                supervisor_start_ticks=1,
                claimed_at=NOW,
                wall_deadline_at=NOW + timedelta(seconds=120),
                lease_expires_at=NOW + timedelta(seconds=30),
                heartbeat_at=NOW,
            )
        )
        file = ReportExportFile(
            id=uuid4(),
            workspace_id=request.workspace_id,
            request_id=export_id,
            attempt_id=attempt_id,
            publication_id=request.publication_id,
            manifest_hash=request.manifest_hash,
            format=request.format,
            renderer_profile=PROFILE,
            renderer_build=BUILD,
            media_type="application/pdf",
            filename="Titer-study-edition-1-abcdef01.pdf",
            byte_length=len(content),
            sha256=digest,
            content=content,
            digests={"profile": PROFILE},
        )
        db.add(file)
        db.flush()
        db.execute(
            ReportExportRequest.__table__.update()
            .where(ReportExportRequest.id == export_id)
            .values(
                state="succeeded",
                output_id=file.id,
                finished_at=NOW,
                control_revision=3,
            )
        )
        db.commit()
    return digest


def test_no_compatible_worker_refuses_the_command_with_export_unavailable(exports):
    response = exports.request()
    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "export_unavailable",
        "renderer_profile": PROFILE,
    }
    assert response.headers["Retry-After"] == "30"
    assert response.headers["Cache-Control"] == "private, no-store"

    register_worker(exports.engine, age_seconds=45)
    assert exports.request().status_code == 503
    with Session(exports.engine) as db:
        assert db.query(ReportExportRequest).count() == 0
        assert db.query(AuditLog).filter(AuditLog.target_type == "report_export").count() == 0


def test_a_fresh_compatible_worker_accepts_the_command_and_pins_the_manifest(exports):
    register_worker(exports.engine)
    response = exports.request(key="export-first", body={"format": "html"})
    assert response.status_code == 202
    receipt = response.json()
    export_id = receipt["result"]["id"]
    assert receipt["result"] == {"kind": "report_export", "id": export_id, "record_revision": "1"}
    assert response.headers["Location"] == f"/api/report-exports/{export_id}"
    assert response.headers["ETag"] == f'"report_export:{export_id}:1"'

    read = exports.client.get(f"/api/report-exports/{export_id}")
    assert read.status_code == 200
    body = read.json()
    assert body["state"] == "queued"
    assert body["format"] == "html"
    assert body["renderer_profile"] == PROFILE
    assert body["manifest_hash"] == manifest_digest(exports.manifest)
    assert body["publication_id"] == str(exports.manifest.publication_id)
    assert body["attempt_count"] == 0
    assert body["output"] is None
    assert body["requester"] == {
        "principal_id": str(DEVELOPER_USER_ID),
        "principal_type": "user",
        "actor_name": "Developer",
        "credential_kind": "development",
    }
    with Session(exports.engine) as db:
        audit = db.query(AuditLog).filter(AuditLog.target_type == "report_export").one()
        assert audit.target_id == export_id

    replay = exports.request(key="export-first", body={"format": "html"})
    assert replay.status_code == 202
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["receipt_id"] == receipt["receipt_id"]
    mismatch = exports.request(key="export-first", body={"format": "pdf"})
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"] == {"code": "idempotency_key_mismatch"}
    with Session(exports.engine) as db:
        assert db.query(ReportExportRequest).count() == 1


@pytest.mark.parametrize(
    "precondition",
    [None, "malformed", "*", 'W/"weak"', '"report_publication:wrong:1"', "stale"],
)
def test_enqueue_requires_the_exact_publication_precondition(exports, precondition):
    etag = f'"report_publication:{exports.manifest.publication_id}:1"'
    if precondition == "stale":
        precondition = f'"report_publication:{exports.manifest.publication_id}:2"'
    headers = {} if precondition is None else {"If-Match": precondition}
    response = exports.request(headers=headers)
    assert response.status_code == (428 if precondition is None else 412)
    assert response.json()["detail"] == (
        {"code": "precondition_required"}
        if precondition is None
        else {
            "code": "precondition_failed",
            "current_record_revision": "1",
            "etag": etag,
        }
    )
    assert response.headers["Cache-Control"] == "private, no-store"
    with Session(exports.engine) as db:
        assert db.query(ReportExportRequest).count() == 0
        assert db.query(CommandReceipt).filter_by(operation="report_exports.create").count() == 0
        assert db.query(AuditLog).filter(AuditLog.target_type == "report_export").count() == 0


@pytest.mark.parametrize("headers", [{}, {"If-Match": "changed"}])
def test_receipt_identity_includes_the_publication_precondition(exports, headers):
    register_worker(exports.engine)
    accepted = exports.request(key="export-precondition")
    assert accepted.status_code == 202
    changed = exports.request(key="export-precondition", headers=headers)
    assert changed.status_code == 409
    assert changed.json()["detail"] == {"code": "idempotency_key_mismatch"}
    with Session(exports.engine) as db:
        assert db.query(ReportExportRequest).count() == 1
        assert db.query(CommandReceipt).filter_by(operation="report_exports.create").count() == 1


@pytest.mark.parametrize("headers", [{}, {"If-Match": "malformed"}])
def test_authorization_precedes_export_precondition(exports, headers):
    hidden = exports.request(uuid4(), headers=headers)
    assert hidden.status_code == 404
    assert hidden.json()["detail"]["code"] == "not_found"
    assert "etag" not in hidden.json()["detail"]
    exports.act_as(exports.viewer)
    denied = exports.request(headers=headers)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "workspace_permission_denied"


def test_an_unknown_publication_is_a_generic_not_found(exports):
    register_worker(exports.engine)
    response = exports.request(uuid4())
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"


def test_a_viewer_may_read_but_not_command(exports):
    register_worker(exports.engine)
    export_id = exports.request().json()["result"]["id"]
    exports.act_as(exports.viewer)
    refused = exports.request()
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "workspace_permission_denied"
    read = exports.client.get(f"/api/report-exports/{export_id}")
    assert read.status_code == 200
    assert read.json()["state"] == "queued"


def test_content_is_not_ready_until_a_file_is_attached(exports):
    register_worker(exports.engine)
    export_id = exports.request().json()["result"]["id"]
    response = exports.client.get(f"/api/report-exports/{export_id}/content")
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "export_not_ready",
        "state": "queued",
        "failure_code": None,
    }


def test_downloads_serve_the_stored_bytes_identically_with_safe_headers(exports):
    register_worker(exports.engine)
    export_id = UUID(exports.request().json()["result"]["id"])
    content = b"%PDF-1.7\n" + bytes(range(256)) * 64
    digest = _attach_file(exports, export_id, content)

    exports.act_as(exports.viewer)
    first = exports.client.get(f"/api/report-exports/{export_id}/content")
    assert first.status_code == 200
    assert first.content == content
    assert first.headers["Content-Type"] == "application/pdf"
    assert first.headers["Content-Length"] == str(len(content))
    assert first.headers["ETag"] == f'"{digest}"'
    assert first.headers["Content-Disposition"] == (
        'attachment; filename="Titer-study-edition-1-abcdef01.pdf"'
    )
    assert first.headers["X-Content-Type-Options"] == "nosniff"
    assert first.headers["Cache-Control"] == "private, no-store"
    second = exports.client.get(f"/api/report-exports/{export_id}/content")
    assert hashlib.sha256(second.content).hexdigest() == digest
    assert second.content == first.content

    status = exports.client.get(f"/api/report-exports/{export_id}").json()
    assert status["state"] == "succeeded"
    assert status["output"]["sha256"] == digest
    assert status["output"]["byte_length"] == len(content)
    assert status["output"]["filename"] == "Titer-study-edition-1-abcdef01.pdf"


def test_a_hidden_publication_hides_its_exports_and_bytes(exports, monkeypatch):
    register_worker(exports.engine)
    export_id = UUID(exports.request().json()["result"]["id"])
    _attach_file(exports, export_id, b"%PDF-1.7 hidden")
    monkeypatch.setattr(report_exports, "load_publication_manifest", lambda *args: None)
    assert exports.client.get(f"/api/report-exports/{export_id}").status_code == 404
    content = exports.client.get(f"/api/report-exports/{export_id}/content")
    assert content.status_code == 404
    assert b"PDF" not in content.content


def test_stored_files_refuse_every_change(exports):
    register_worker(exports.engine)
    export_id = UUID(exports.request().json()["result"]["id"])
    _attach_file(exports, export_id, b"%PDF-1.7 fixed")
    with Session(exports.engine) as db:
        file = db.query(ReportExportFile).one()
        file.content = b"%PDF-1.7 changed"
        with pytest.raises(Exception, match="report export files are immutable"):
            db.commit()
        db.rollback()
        db.delete(db.query(ReportExportFile).one())
        with pytest.raises(Exception, match="report export files are immutable"):
            db.commit()
        db.rollback()
        request = db.get_one(ReportExportRequest, export_id)
        request.format = "html"
        request.control_revision += 1
        with pytest.raises(Exception, match="request identity is immutable"):
            db.commit()


def test_export_enqueue_refuses_service_identity(exports):
    service_id = uuid4()
    with Session(exports.engine) as db:
        db.add(ServicePrincipal(id=service_id, name="Export service", api_key_hash="c" * 64))
        db.flush()
        db.add(WorkspaceMembership(
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            service_principal_id=service_id,
            role_id=db.scalar(select(Role.id).where(Role.name == "technician")),
        ))
        db.commit()
    exports.act_as(Principal(
        id=service_id, display_name="Export service", principal_type="service",
        credential_type="api_key", api_key_hash="c" * 64, roles=["technician"],
    ))
    response = exports.request()
    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "export_human_session_required"}
    with Session(exports.engine) as db:
        assert db.query(ReportExportRequest).count() == 0
