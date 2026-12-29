"""Integration tests for opt-in delegated ``export:read`` scope and migration 0186."""

from __future__ import annotations

import json
import zipfile
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.digests import short_fingerprint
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
    TECHNICIAN,
    VIEWER,
    _bearer,
    _mint,
    _sign_in,
)
from tests.delegated_fixtures import delegated as delegated
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = [pytest.mark.integration]


def test_migration_0186_export_read_scope_round_trip(guarded_database):
    previous = "superseded_snapshots_20261228"
    current = "export_read_scope_20261228"
    target = prepared_target(guarded_database, "export_read_scope", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
            ).scalar_one()
            user_id = connection.execute(
                text(
                    "INSERT INTO users (email, display_name)"
                    " VALUES (:email, 'Scope Migration User') RETURNING id"
                ),
                {"email": f"mig-{uuid4()}@example.test"},
            ).scalar_one()

        upgraded = _alembic(target, "upgrade", current)
        assert upgraded.returncode == 0, upgraded.stderr

        cred_id = uuid4()
        digest = uuid4().hex + uuid4().hex
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO delegated_credentials ("
                    " id, workspace_id, user_id, name, secret_hash, fingerprint,"
                    " role_ceiling, resource_mode, expires_at"
                    ") VALUES ("
                    " :id, :ws, :uid, 'export cred', :digest, :fp,"
                    " 'scientist', 'workspace', CURRENT_TIMESTAMP + interval '30 days'"
                    ")"
                ),
                {
                    "id": cred_id,
                    "ws": workspace_id,
                    "uid": user_id,
                    "digest": digest,
                    "fp": short_fingerprint(digest.encode()),
                },
            )
            connection.execute(
                text(
                    "INSERT INTO delegated_credential_scopes (credential_id, scope)"
                    " VALUES (:id, 'export:read')"
                ),
                {"id": cred_id},
            )

        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr

        with engine.begin() as connection:
            remaining = connection.execute(
                text("SELECT scope FROM delegated_credential_scopes WHERE credential_id = :id"),
                {"id": cred_id},
            ).all()
            assert remaining == []

        with engine.begin() as connection:
            cred2_id = uuid4()
            digest2 = uuid4().hex + uuid4().hex
            connection.execute(
                text(
                    "INSERT INTO delegated_credentials ("
                    " id, workspace_id, user_id, name, secret_hash, fingerprint,"
                    " role_ceiling, resource_mode, expires_at"
                    ") VALUES ("
                    " :id, :ws, :uid, 'rejected cred', :digest, :fp,"
                    " 'scientist', 'workspace', CURRENT_TIMESTAMP + interval '30 days'"
                    ")"
                ),
                {
                    "id": cred2_id,
                    "ws": workspace_id,
                    "uid": user_id,
                    "digest": digest2,
                    "fp": short_fingerprint(digest2.encode()),
                },
            )
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "INSERT INTO delegated_credential_scopes (credential_id, scope)"
                        " VALUES (:id, 'export:read')"
                    ),
                    {"id": cred2_id},
                )

        reupgraded = _alembic(target, "upgrade", current)
        assert reupgraded.returncode == 0, reupgraded.stderr
    finally:
        engine.dispose()


def test_non_admin_scientist_cannot_mint_export_read_scope(delegated):
    client, engine = delegated

    refused = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "scientist export attempt",
            "scopes": ["export:read"],
            "role_ceiling": "scientist",
            "resource_mode": "workspace",
        },
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "workspace_permission_denied"}
    with Session(engine) as db:
        assert db.query(DelegatedCredential).count() == 0


def test_workspace_admin_can_mint_export_read_within_scientist_ceiling_only(delegated):
    client, _ = delegated
    _sign_in(client, ADMIN)

    minted = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "admin export agent",
            "scopes": ["export:read"],
            "role_ceiling": "scientist",
            "resource_mode": "workspace",
        },
    )
    assert minted.status_code == 201, minted.text
    assert minted.json()["credential"]["scopes"] == ["export:read"]
    assert minted.json()["credential"]["role_ceiling"] == "scientist"

    widened = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "admin ceiling attempt",
            "scopes": ["export:read"],
            "role_ceiling": "admin",
            "resource_mode": "workspace",
        },
    )
    assert widened.status_code == 422, widened.text


def test_data_read_credential_is_refused_both_export_routes(delegated):
    client, _ = delegated
    secret, _ = _mint(client, scopes=["data:read"], role_ceiling="scientist")
    headers = _bearer(secret)

    run_export = client.get(f"/api/runs/{FIRST_RUN}/export", headers=headers)
    ws_export = client.get("/api/workspace-export", headers=headers)

    for response in (run_export, ws_export):
        assert response.status_code == 403, response.text
        assert response.json()["detail"] == {"code": "delegated_scope_denied"}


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
