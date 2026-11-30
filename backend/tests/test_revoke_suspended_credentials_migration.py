"""Revision revoke_suspended_20261106_01 revokes credentials whose authority already ended."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from app.core.digests import short_fingerprint
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "ph_au_units_20261027_01"
REVISION = "revoke_suspended_20261106_01"
QUARANTINE = "00000000-0000-4000-8000-000000000099"

# name: (workspace status, account active, membership active or None for no row)
HOLDERS = {
    "live": ("active", True, True),
    "removed_member": ("active", True, False),
    "never_member": ("active", True, None),
    "deactivated": ("active", False, True),
    "archived": ("archived", True, True),
    "quarantined": ("quarantined", True, True),
}
EXPECTED = {
    "live": None,
    "removed_member": "membership_revoked",
    "never_member": "membership_revoked",
    "deactivated": "user_deactivated",
    "archived": "workspace_archived",
    "quarantined": "workspace_quarantined",
    "already_revoked": "revoked_by_holder",
}
REVOKED_HERE = {
    name: reason for name, reason in EXPECTED.items() if reason not in (None, "revoked_by_holder")
}


def _credential(connection, workspace_id, user_id, *, revoked: bool = False):
    credential_id = uuid4()
    digest = uuid4().hex + uuid4().hex
    connection.execute(
        text(
            "INSERT INTO delegated_credentials (id, workspace_id, user_id, name, secret_hash,"
            " fingerprint, role_ceiling, resource_mode, expires_at)"
            " VALUES (:id, :workspace_id, :user_id, 'Synthetic agent', :digest, :fingerprint,"
            " 'viewer', 'workspace', now() + interval '30 days')"
        ),
        {
            "id": credential_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "digest": digest,
            "fingerprint": short_fingerprint(digest.encode()),
        },
    )
    connection.execute(
        text(
            "INSERT INTO delegated_credential_scopes (credential_id, scope)"
            " VALUES (:id, 'data:read')"
        ),
        {"id": credential_id},
    )
    if revoked:
        connection.execute(
            text(
                "UPDATE delegated_credentials SET revoked_at = now(),"
                " revoked_reason = 'revoked_by_holder' WHERE id = :id"
            ),
            {"id": credential_id},
        )
    return credential_id


def _workspace(connection, name: str, status: str):
    if status == "quarantined":
        return QUARANTINE
    return connection.execute(
        text(
            "INSERT INTO workspaces (slug, name, status) VALUES (:slug, :slug, :status) RETURNING id"
        ),
        {"slug": f"revoke-{name.replace('_', '-')}", "status": status},
    ).scalar_one()


def _seed(engine) -> dict[str, object]:
    ids = {}
    with engine.begin() as connection:
        role_id = connection.execute(
            text("SELECT id FROM roles WHERE name = 'viewer'")
        ).scalar_one()
        for name, (status, user_active, member_active) in HOLDERS.items():
            workspace_id = _workspace(connection, name, status)
            user_id = connection.execute(
                text(
                    "INSERT INTO users (email, display_name, is_active)"
                    " VALUES (:email, 'Synthetic bearer', :active) RETURNING id"
                ),
                {"email": f"{name}-{uuid4()}@example.test", "active": user_active},
            ).scalar_one()
            if member_active is not None:
                connection.execute(
                    text(
                        "INSERT INTO workspace_memberships (workspace_id, user_id, role_id,"
                        " is_active) VALUES (:workspace_id, :user_id, :role_id, :active)"
                    ),
                    {
                        "workspace_id": workspace_id,
                        "user_id": user_id,
                        "role_id": role_id,
                        "active": member_active,
                    },
                )
            ids[name] = _credential(connection, workspace_id, user_id)
            if name == "removed_member":
                ids["already_revoked"] = _credential(
                    connection, workspace_id, user_id, revoked=True
                )
    return ids


def _reasons(engine, ids) -> dict[str, str | None]:
    with engine.connect() as connection:
        rows = dict(
            connection.execute(text("SELECT id, revoked_reason FROM delegated_credentials"))
            .tuples()
            .all()
        )
    return {name: rows[credential_id] for name, credential_id in ids.items()}


def _audited(engine, ids) -> dict[str, tuple]:
    names = {str(credential_id): name for name, credential_id in ids.items()}
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT target_id, before_json, after_json FROM audit_logs"
                " WHERE target_type = 'delegated_credential'"
            )
        ).tuples()
        return {
            names[target_id]: (before["status"], after["status"], after["revoked_reason"])
            for target_id, before, after in rows
        }


def test_suspended_credentials_are_revoked_with_their_reason_and_audited(guarded_database):
    target = prepared_target(guarded_database, "revoke_suspended", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        ids = _seed(engine)

        upgrade = _alembic(target, "upgrade", REVISION)

        assert upgrade.returncode == 0, upgrade.stderr
        assert _reasons(engine, ids) == EXPECTED
        assert _audited(engine, ids) == {
            name: ("active", "revoked", reason) for name, reason in REVOKED_HERE.items()
        }

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", REVISION)
        assert again.returncode == 0, again.stderr
        assert _reasons(engine, ids) == EXPECTED
        assert len(_audited(engine, ids)) == len(REVOKED_HERE)
    finally:
        engine.dispose()
