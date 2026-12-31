"""Integration tests for opt-in delegated ``export:read`` scope."""

from __future__ import annotations

import json
import zipfile
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACE_ADMIN_USER_ID,
)
from app.models.domain import AuditAction, AuditLog, DelegatedCredential, Run, TargetType
from app.portable.fermplot.workspace_bundle import (
    AUDIT_MEMBER,
    MANIFEST_MEMBER,
    verify_workspace_bundle,
)
from tests.delegated_fixtures import (
    ADMIN,
    FIRST_RUN,
    HUMAN,
    SANDBOX,
    SCIENTIST,
    SECOND_RUN,
    STUDY,
    TECHNICIAN,
    VIEWER,
    _bearer,
    _mint,
    _sign_in,
)
from tests.delegated_fixtures import delegated as delegated

pytestmark = [pytest.mark.integration]


def test_only_a_workspace_admin_mints_export_read_and_only_that_scope_exports(delegated):
    client, engine = delegated

    def mint(role_ceiling: str):
        return client.post(
            "/api/api-tokens",
            headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
            json={
                "name": "export agent",
                "scopes": ["export:read"],
                "role_ceiling": role_ceiling,
                "resource_mode": "workspace",
            },
        )

    refused = mint("scientist")
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "workspace_permission_denied"}
    with Session(engine) as db:
        assert db.query(DelegatedCredential).count() == 0

    secret, _ = _mint(client, scopes=["data:read"], role_ceiling="scientist")
    for path in (f"/api/runs/{FIRST_RUN}/export", "/api/workspace-export"):
        unscoped = client.get(path, headers=_bearer(secret))
        assert unscoped.status_code == 403, unscoped.text
        assert unscoped.json()["detail"] == {"code": "delegated_scope_denied"}

    _sign_in(client, ADMIN)
    minted = mint("scientist")
    assert minted.status_code == 201, minted.text
    assert minted.json()["credential"]["scopes"] == ["export:read"]
    assert minted.json()["credential"]["role_ceiling"] == "scientist"
    assert mint("admin").status_code == 422


def test_fixed_run_export_read_enforces_allowlist_excludes_audit_and_logs_dual_identity(
    delegated, tmp_path
):
    client, engine = delegated
    foreign_run_id = uuid4()
    with Session(engine) as db:
        db.add(
            Run(
                id=foreign_run_id,
                workspace_id=COMPANY_HISTORY_ID,
                name="Foreign Run",
                status="completed",
            )
        )
        db.commit()

    _sign_in(client, ADMIN)
    secret, payload = _mint(
        client,
        scopes=["export:read"],
        role_ceiling="scientist",
        resource_mode="runs",
        run_ids=[str(FIRST_RUN)],
    )
    cred_id = payload["credential"]["id"]
    fingerprint = payload["credential"]["fingerprint"]
    headers = _bearer(secret)

    allowed = client.get(f"/api/runs/{FIRST_RUN}/export?include=metadata,audit", headers=headers)
    assert allowed.status_code == 200, allowed.text
    assert allowed.headers["content-type"] == "application/zip"

    archive_path = tmp_path / "run-export.zip"
    archive_path.write_bytes(allowed.content)
    with zipfile.ZipFile(archive_path, "r") as archive:
        names = set(archive.namelist())
        assert AUDIT_MEMBER not in names
        manifest = json.loads(archive.read(MANIFEST_MEMBER))
        assert manifest["components"]["audit"]["included"] is False

    unlisted = client.get(f"/api/runs/{SECOND_RUN}/export?include=metadata", headers=headers)
    assert unlisted.status_code == 404, unlisted.text
    assert unlisted.json()["detail"] == {"code": "not_found"}

    foreign = client.get(f"/api/runs/{foreign_run_id}/export?include=metadata", headers=headers)
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["detail"] == {"code": "not_found"}

    ws_refused = client.get("/api/workspace-export", headers=headers)
    assert ws_refused.status_code == 403, ws_refused.text
    assert ws_refused.json()["detail"] == {"code": "delegated_resource_denied"}

    with Session(engine) as db:
        audits = (
            db.query(AuditLog)
            .filter(
                AuditLog.workspace_id == DEVELOPMENT_SANDBOX_ID,
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.RUN.value,
            )
            .all()
        )
        assert len(audits) == 1
        row = audits[0]
        assert row.target_id == str(FIRST_RUN)
        assert row.principal_id == WORKSPACE_ADMIN_USER_ID
        assert row.actor == "Workspace Administrator"
        assert row.after_json is not None
        assert row.after_json["components"] == ["metadata"]
        assert row.after_json["delegated_credential_id"] == cred_id
        assert row.after_json["delegated_fingerprint"] == fingerprint
        assert row.after_json["credential_type"] == "delegated"


def test_workspace_export_read_returns_verified_scientific_bundle_without_pii_or_audit(
    delegated, tmp_path
):
    client, engine = delegated
    _sign_in(client, ADMIN)
    secret, payload = _mint(
        client,
        scopes=["export:read"],
        role_ceiling="scientist",
        resource_mode="workspace",
    )
    cred_id = payload["credential"]["id"]
    fingerprint = payload["credential"]["fingerprint"]
    headers = _bearer(secret)

    response = client.get("/api/workspace-export", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert "no-store" in response.headers["cache-control"].lower()

    archive_path = tmp_path / "scientific-workspace.zip"
    archive_path.write_bytes(response.content)
    report = verify_workspace_bundle(archive_path)
    assert report.ok is True, report.errors
    assert report.export_scope == "scientific"
    assert report.workspace_id == SANDBOX

    with zipfile.ZipFile(archive_path, "r") as archive:
        names = set(archive.namelist())
        assert AUDIT_MEMBER not in names
        manifest = json.loads(archive.read(MANIFEST_MEMBER))
        assert manifest["export_scope"] == "scientific"
        assert manifest["counts"]["audit_events"] == 0
        assert manifest["counts"]["runs"] >= 2

        bundle_bytes = b"".join(archive.read(name) for name in sorted(names))
        for sensitive in (
            SCIENTIST,
            ADMIN,
            VIEWER,
            TECHNICIAN,
            "@fermplot.local",
            fingerprint,
            cred_id,
        ):
            assert sensitive.encode() not in bundle_bytes

    superseded_opt_in = client.get(
        "/api/workspace-export?include_superseded_snapshots=true", headers=headers
    )
    assert superseded_opt_in.status_code == 403, superseded_opt_in.text
    assert superseded_opt_in.json()["detail"] == {"code": "workspace_permission_denied"}

    superseded_route = client.get(
        f"/api/runs/{FIRST_RUN}/superseded-snapshots/{uuid4()}", headers=headers
    )
    assert superseded_route.status_code == 403, superseded_route.text
    assert superseded_route.json()["detail"] == {"code": "delegated_route_denied"}

    with Session(engine) as db:
        audits = (
            db.query(AuditLog)
            .filter(
                AuditLog.workspace_id == DEVELOPMENT_SANDBOX_ID,
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.WORKSPACE.value,
                AuditLog.target_id == SANDBOX,
            )
            .all()
        )
        assert len(audits) == 1
        row = audits[0]
        assert row.principal_id == WORKSPACE_ADMIN_USER_ID
        assert row.actor == "Workspace Administrator"
        assert row.after_json is not None
        assert row.after_json["export_scope"] == "scientific"
        assert row.after_json["delegated_credential_id"] == cred_id
        assert row.after_json["delegated_fingerprint"] == fingerprint
        assert row.after_json["credential_type"] == "delegated"


def test_human_non_admin_scientist_remains_refused_on_workspace_export(delegated, tmp_path):
    client, _ = delegated

    scientist_refused = client.get("/api/workspace-export", headers=HUMAN)
    assert scientist_refused.status_code == 403, scientist_refused.text
    assert scientist_refused.json()["detail"] == {"code": "workspace_permission_denied"}

    _sign_in(client, ADMIN)
    admin_ok = client.get("/api/workspace-export", headers=HUMAN)
    assert admin_ok.status_code == 200, admin_ok.text
    full_path = tmp_path / "full-workspace.zip"
    full_path.write_bytes(admin_ok.content)
    report = verify_workspace_bundle(full_path)
    assert report.ok is True, report.errors
    assert report.export_scope == "full"
    with zipfile.ZipFile(full_path, "r") as archive:
        assert AUDIT_MEMBER in set(archive.namelist())
        manifest = json.loads(archive.read(MANIFEST_MEMBER))
        assert manifest["export_scope"] == "full"
        assert UUID(manifest["workspace"]["id"]) == DEVELOPMENT_SANDBOX_ID


def test_delegated_search_and_exports_exclude_discussion(delegated, tmp_path):
    client, _ = delegated
    _sign_in(client, ADMIN)
    secret, _ = _mint(
        client, scopes=["data:read", "experiments:read", "export:read"], role_ceiling="scientist"
    )
    headers = _bearer(secret)
    for subject, subject_id in (("run", FIRST_RUN), ("experiment", STUDY)):
        path = f"/api/notes/{subject}/{subject_id}"
        created = client.post(
            path, headers={**HUMAN, "Idempotency-Key": str(uuid4())}, json={"text": "Leaky vial"}
        )
        assert created.is_success, created.text
        assert client.get(path, headers=headers).status_code == 403
        collection = subject + "s"
        search = f"/api/{collection}?search=leaky"
        assert client.get(search, headers=HUMAN).json()[collection]
        assert client.get(search, headers=headers).json()[collection] == []
    for path in (f"/api/runs/{FIRST_RUN}/export?include=metadata", "/api/workspace-export"):
        response = client.get(path, headers=headers)
        assert response.is_success, response.text
        archive = tmp_path / "delegated.zip"
        archive.write_bytes(response.content)
        with zipfile.ZipFile(archive) as bundle:
            assert "notes.jsonl" not in bundle.namelist()
            assert all(b"Leaky vial" not in bundle.read(name) for name in bundle.namelist())
