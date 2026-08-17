"""Integration coverage for versioned workspace audit hashes."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints.audit import get_workspace_audit_logs
from app.schemas.auth import Principal, WorkspaceAccess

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
