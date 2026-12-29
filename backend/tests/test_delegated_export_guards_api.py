"""Integration guard tests for delegated ``export:read`` isolation, demotion, and cleanup."""

from __future__ import annotations

import json
import zipfile
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.endpoints import run_export as run_export_ep
from app.api.endpoints import workspace_export as ws_export_ep
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID, WORKSPACE_ADMIN_USER_ID
from app.models.domain import (
    CurationAction,
    DataSource,
    Role,
    UploadedFile,
    WorkspaceMembership,
)
from app.services.run_export_sources import SHARED_UPLOAD_OUTSIDE_SCOPE
from tests.delegated_fixtures import (
    ADMIN,
    FIRST_RUN,
    SECOND_RUN,
    _bearer,
    _mint,
    _sign_in,
)
from tests.delegated_fixtures import delegated as delegated

pytestmark = [pytest.mark.integration]


def test_fixed_run_export_omits_shared_upload_and_multi_run_curation(
    delegated, tmp_path, monkeypatch
):
    client, engine = delegated
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    shared_file = tmp_path / "shared-plate.csv"
    shared_file.write_text("time_h,run_a,run_b\n0,1.0,999.0\n", encoding="utf-8")

    with Session(engine) as db:
        upload = UploadedFile(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            filename="shared-plate.csv",
            file_path="shared-plate.csv",
            file_size=shared_file.stat().st_size,
            status="completed",
        )
        db.add(upload)
        db.flush()
        for target_run in (FIRST_RUN, SECOND_RUN):
            db.add(
                DataSource(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=target_run,
                    uploaded_file_id=upload.id,
                    source_type="csv_upload",
                    source_kind="timeseries",
                    checksum="",
                )
            )
        db.add(
            CurationAction(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                action_type="mark_invalid",
                target_identity={"run_b_secret_value": 999.0},
                audit_target_metadata={"run_ids": [str(FIRST_RUN), str(SECOND_RUN)]},
                reason="cross-run action",
                actor="Workspace Administrator",
            )
        )
        db.add(
            CurationAction(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                action_type="mark_invalid",
                target_identity={"run_a_only": True},
                audit_target_metadata={"run_ids": [str(FIRST_RUN)]},
                reason="single-run action",
                actor="Workspace Administrator",
            )
        )
        db.commit()

    _sign_in(client, ADMIN)
    secret, _ = _mint(
        client,
        scopes=["export:read"],
        role_ceiling="scientist",
        resource_mode="runs",
        run_ids=[str(FIRST_RUN)],
    )
    response = client.get(
        f"/api/runs/{FIRST_RUN}/export?include=metadata,sources",
        headers=_bearer(secret),
    )
    assert response.status_code == 200, response.text
    zip_path = tmp_path / "fixed-run-isolation.zip"
    zip_path.write_bytes(response.content)
    with zipfile.ZipFile(zip_path, "r") as archive:
        names = set(archive.namelist())
        assert not any(name.startswith("sources/") for name in names)
        manifest = json.loads(archive.read("manifest.json"))
        omitted = manifest["components"]["sources"]["omitted"]
        assert any(entry["reason"] == SHARED_UPLOAD_OUTSIDE_SCOPE for entry in omitted)
        curations_raw = archive.read("curation_actions.json").decode()
        reasons = [entry["reason"] for entry in json.loads(curations_raw)]
        assert "single-run action" in reasons
        assert "cross-run action" not in reasons
        assert str(SECOND_RUN) not in curations_raw


def test_admin_demotion_immediately_closes_delegated_export_read(delegated):
    client, engine = delegated
    _sign_in(client, ADMIN)
    secret, _ = _mint(
        client,
        scopes=["export:read"],
        role_ceiling="scientist",
        resource_mode="workspace",
    )
    headers = _bearer(secret)
    assert client.get("/api/workspace-export", headers=headers).status_code == 200

    with Session(engine) as db:
        scientist_role_id = db.query(Role.id).filter(Role.name == "scientist").scalar()
        membership = (
            db.query(WorkspaceMembership)
            .filter(
                WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
                WorkspaceMembership.user_id == WORKSPACE_ADMIN_USER_ID,
            )
            .one()
        )
        membership.role_id = scientist_role_id
        db.commit()

    ws_refused = client.get("/api/workspace-export", headers=headers)
    assert ws_refused.status_code == 403, ws_refused.text
    assert ws_refused.json()["detail"] == {"code": "workspace_permission_denied"}

    run_refused = client.get(
        f"/api/runs/{FIRST_RUN}/export?include=metadata",
        headers=headers,
    )
    assert run_refused.status_code == 403, run_refused.text
    assert run_refused.json()["detail"] == {"code": "workspace_permission_denied"}


def test_revocation_during_export_preparation_unlinks_temp_zip(delegated, monkeypatch):
    client, engine = delegated
    _sign_in(client, ADMIN)

    for label, url, module, fn_name in (
        (
            "run",
            f"/api/runs/{FIRST_RUN}/export?include=metadata",
            run_export_ep,
            "prepare_run_bundle",
        ),
        ("workspace", "/api/workspace-export", ws_export_ep, "prepare_workspace_bundle"),
    ):
        secret, payload = _mint(
            client,
            name=f"revoke-mid-{label}",
            scopes=["export:read"],
            role_ceiling="scientist",
            resource_mode="workspace",
        )
        cred_id = UUID(payload["credential"]["id"])
        seen_paths = []
        original = getattr(module, fn_name)

        def _prepare_and_revoke(*args, _orig=original, _cid=cred_id, _seen=seen_paths, **kwargs):
            result = _orig(*args, **kwargs)
            _seen.append(result.path if hasattr(result, "path") else result)
            with Session(engine) as db:
                db.execute(
                    text(
                        "UPDATE delegated_credentials "
                        "SET revoked_at = CURRENT_TIMESTAMP, revoked_reason = 'revoked_by_holder' "
                        "WHERE id = :cid"
                    ),
                    {"cid": _cid},
                )
                db.commit()
            return result

        monkeypatch.setattr(module, fn_name, _prepare_and_revoke)
        refused = client.get(url, headers=_bearer(secret))
        assert refused.status_code == 401, refused.text
        assert len(seen_paths) == 1
        assert not seen_paths[0].exists()


def test_admin_demotion_during_export_preparation_refuses_and_unlinks_temp_zip(
    delegated, monkeypatch
):
    client, engine = delegated
    _sign_in(client, ADMIN)
    secret, _ = _mint(
        client,
        name="demote-mid-workspace-export",
        scopes=["export:read"],
        role_ceiling="scientist",
        resource_mode="workspace",
    )
    seen_paths = []
    original = ws_export_ep.prepare_workspace_bundle

    def _prepare_and_demote(*args, **kwargs):
        result = original(*args, **kwargs)
        seen_paths.append(result.path)
        with Session(engine) as db:
            scientist_role_id = db.query(Role.id).filter(Role.name == "scientist").scalar()
            membership = (
                db.query(WorkspaceMembership)
                .filter(
                    WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
                    WorkspaceMembership.user_id == WORKSPACE_ADMIN_USER_ID,
                )
                .one()
            )
            membership.role_id = scientist_role_id
            db.commit()
        return result

    monkeypatch.setattr(ws_export_ep, "prepare_workspace_bundle", _prepare_and_demote)
    refused = client.get("/api/workspace-export", headers=_bearer(secret))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "workspace_permission_denied"}
    assert len(seen_paths) == 1
    assert not seen_paths[0].exists()
