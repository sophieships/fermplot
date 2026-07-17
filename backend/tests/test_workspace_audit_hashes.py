"""Integration coverage for versioned workspace audit hashes."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints.audit import get_workspace_audit_logs, verify_audit_logs
from app.schemas.auth import Principal, WorkspaceAccess

BACKEND_ROOT = Path(__file__).resolve().parents[1]
V1_REVISION = "0008_job_workspace_snapshot"


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


def _request(client_ip: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/audit-logs/verify",
            "headers": [],
            "query_string": b"",
            "client": (client_ip, 12345),
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )


def _platform_admin() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="audit-admin",
        principal_type="service",
        roles=["admin"],
        platform_roles=["admin"],
    )


def _workspace_admin(workspace_id) -> Principal:
    access = WorkspaceAccess(
        id=workspace_id,
        slug="audit-workspace-a",
        name="Audit Workspace A",
        role="admin",
    )
    return Principal(
        id=uuid4(),
        display_name="workspace-admin",
        principal_type="user",
        roles=["admin"],
        workspaces=[access],
        active_workspace=access,
    )


async def _streaming_body(response) -> str:
    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks).decode()


@pytest.mark.acceptance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_mixed_audit_hash_versions_verify_without_rewriting(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """A v1 row and workspace/global v2 rows should form one valid chain."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    config = _alembic_config(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)
    workspace_a = uuid4()
    workspace_b = uuid4()
    event_time = datetime(2026, 7, 17, 12, tzinfo=timezone.utc)

    try:
        command.downgrade(config, V1_REVISION)
        with engine.begin() as connection:
            v1_hash = connection.execute(
                text(
                    """
                    INSERT INTO audit_logs (
                        event_time, actor, action, target_type, target_id
                    )
                    VALUES (
                        :event_time, 'legacy-actor', 'create', 'run', 'legacy-run'
                    )
                    RETURNING row_hash
                    """
                ),
                {"event_time": event_time},
            ).scalar_one()

        command.upgrade(config, "head")
        with engine.begin() as connection:
            preserved_hash = connection.execute(
                text("SELECT row_hash FROM audit_logs WHERE target_id = 'legacy-run'")
            ).scalar_one()
            assert preserved_hash == v1_hash

            for workspace_id, slug in (
                (workspace_a, "audit-workspace-a"),
                (workspace_b, "audit-workspace-b"),
            ):
                connection.execute(
                    text(
                        """
                        INSERT INTO workspaces (id, slug, name)
                        VALUES (:workspace_id, :slug, :slug)
                        """
                    ),
                    {"workspace_id": workspace_id, "slug": slug},
                )

            workspace_row_id = connection.execute(
                text(
                    """
                    INSERT INTO audit_logs (
                        event_time, actor, action, target_type, target_id,
                        workspace_id
                    )
                    VALUES (
                        :event_time, 'workspace-actor', 'update', 'run',
                        'workspace-run', :workspace_id
                    )
                    RETURNING id
                    """
                ),
                {
                    "event_time": event_time,
                    "workspace_id": workspace_a,
                },
            ).scalar_one()
            connection.execute(
                text(
                    """
                    INSERT INTO audit_logs (
                        event_time, actor, action, target_type, target_id
                    )
                    VALUES (
                        :event_time, 'platform-actor', 'update', 'metric',
                        'global-metric'
                    )
                    """
                ),
                {"event_time": event_time},
            )

        with Session(engine) as db:
            healthy = await verify_audit_logs(
                request=_request("127.0.0.21"),
                from_id=None,
                limit=1000,
                actor=_platform_admin(),
                db=db,
            )
        assert healthy.valid is True
        assert healthy.checked == 3

        with engine.begin() as connection:
            versions = connection.execute(
                text(
                    """
                    SELECT target_id, workspace_id, hash_version
                    FROM audit_logs
                    ORDER BY id
                    """
                )
            ).all()
        assert versions == [
            ("legacy-run", None, 1),
            ("workspace-run", workspace_a, 2),
            ("global-metric", None, 2),
        ]

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE audit_logs
                    SET workspace_id = :workspace_id
                    WHERE id = :audit_id
                    """
                ),
                {"workspace_id": workspace_b, "audit_id": workspace_row_id},
            )
        with Session(engine) as db:
            tampered_workspace = await verify_audit_logs(
                request=_request("127.0.0.22"),
                from_id=None,
                limit=1000,
                actor=_platform_admin(),
                db=db,
            )
        assert tampered_workspace.valid is False
        assert tampered_workspace.broken_at_id == workspace_row_id

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE audit_logs
                    SET workspace_id = :workspace_id,
                        hash_version = 1
                    WHERE id = :audit_id
                    """
                ),
                {"workspace_id": workspace_a, "audit_id": workspace_row_id},
            )
        with Session(engine) as db:
            wrong_version = await verify_audit_logs(
                request=_request("127.0.0.23"),
                from_id=None,
                limit=1000,
                actor=_platform_admin(),
                db=db,
            )
        assert wrong_version.valid is False
        assert wrong_version.broken_at_id == workspace_row_id
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.mark.integration
def test_audit_v2_downgrade_refuses_identity_loss(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Downgrade should stop once a workspace-aware hash has been written."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    config = _alembic_config(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO audit_logs (
                        event_time, actor, action, target_type, target_id
                    )
                    VALUES (
                        '2026-07-17 12:00:00+00', 'platform-actor',
                        'update', 'metric', 'global-metric'
                    )
                    """
                )
            )
        with pytest.raises(RuntimeError, match="version 2 rows"):
            command.downgrade(config, V1_REVISION)
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.mark.acceptance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_workspace_audit_list_and_export_exclude_other_scopes(
    guarded_database,
):
    """Workspace admins should see only their active workspace's v2 rows."""
    engine = create_engine(guarded_database.migration_database_url)
    workspace_a = uuid4()
    workspace_b = uuid4()
    event_time = datetime(2026, 7, 17, 12, tzinfo=timezone.utc)
    try:
        with engine.begin() as connection:
            for workspace_id, slug in (
                (workspace_a, "audit-workspace-a"),
                (workspace_b, "audit-workspace-b"),
            ):
                connection.execute(
                    text(
                        """
                        INSERT INTO workspaces (id, slug, name)
                        VALUES (:workspace_id, :slug, :slug)
                        """
                    ),
                    {"workspace_id": workspace_id, "slug": slug},
                )
            for target_id, workspace_id in (
                ("visible-run", workspace_a),
                ("hidden-run", workspace_b),
                ("global-metric", None),
            ):
                connection.execute(
                    text(
                        """
                        INSERT INTO audit_logs (
                            event_time, actor, action, target_type, target_id,
                            workspace_id
                        )
                        VALUES (
                            :event_time, 'audit-actor', 'update', 'run',
                            :target_id, :workspace_id
                        )
                        """
                    ),
                    {
                        "event_time": event_time,
                        "target_id": target_id,
                        "workspace_id": workspace_id,
                    },
                )

        with Session(engine) as db:
            result = await get_workspace_audit_logs(
                request=_request("127.0.0.31"),
                actor_filter=None,
                action=None,
                target_type=None,
                target_id=None,
                from_date=None,
                to_date=None,
                limit=50,
                offset=0,
                response_format=None,
                actor=_workspace_admin(workspace_a),
                db=db,
            )
            export = await get_workspace_audit_logs(
                request=_request("127.0.0.32"),
                actor_filter=None,
                action=None,
                target_type=None,
                target_id=None,
                from_date=None,
                to_date=None,
                limit=50,
                offset=0,
                response_format="csv",
                actor=_workspace_admin(workspace_a),
                db=db,
            )

        assert result.total == 1
        assert result.logs[0].target_id == "visible-run"
        assert result.logs[0].workspace_id == workspace_a
        assert result.logs[0].hash_version == 2

        body = await _streaming_body(export)
        assert "visible-run" in body
        assert "hidden-run" not in body
        assert "global-metric" not in body
        assert "workspace_id" in body.splitlines()[0]
        assert "hash_version" in body.splitlines()[0]
    finally:
        engine.dispose()
