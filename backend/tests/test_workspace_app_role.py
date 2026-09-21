"""Integration coverage for workspace-table application-role grants."""

from __future__ import annotations

from uuid import uuid4

import psycopg
from psycopg import sql
import pytest
from sqlalchemy.engine import make_url

from app.db.app_role import ensure_app_role

pytestmark = pytest.mark.core


def _psycopg_url(database_url: str, **changes: str) -> str:
    return (
        make_url(database_url)
        .set(drivername="postgresql", **changes)
        .render_as_string(hide_password=False)
    )


@pytest.mark.integration
def test_genuine_app_role_can_mutate_workspace_tables(guarded_database):
    migration_url = guarded_database.migration_database_url
    role_name = f"fermplot_test_workspace_{uuid4().hex[:12]}"
    password = f"pw-{uuid4().hex}"
    app_url = _psycopg_url(
        migration_url,
        username=role_name,
        password=password,
    )
    workspace_id = uuid4()

    ensure_app_role(app_dsn=app_url, migration_dsn=migration_url)
    try:
        with psycopg.connect(app_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO workspaces (id, slug, name)
                    VALUES (%s, %s, %s)
                    """,
                    (workspace_id, f"app-role-{workspace_id.hex}", "App Role Test"),
                )
                cursor.execute(
                    "UPDATE workspaces SET status = 'archived' WHERE id = %s",
                    (workspace_id,),
                )
                cursor.execute(
                    "DELETE FROM workspaces WHERE id = %s",
                    (workspace_id,),
                )
    finally:
        owner_url = _psycopg_url(migration_url)
        with psycopg.connect(owner_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role_name))
                )
                cursor.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(
                        sql.Identifier(role_name)
                    )
                )
