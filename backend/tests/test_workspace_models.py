"""Database enforcement of membership identity and uniqueness."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.core, pytest.mark.integration]


def test_membership_requires_exactly_one_principal_and_unique_scope(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    workspace, user, service = uuid4(), uuid4(), uuid4()
    insert = text("""
        INSERT INTO workspace_memberships
            (workspace_id, role_id, user_id, service_principal_id, is_active)
        VALUES (:workspace, :role, :user, :service, :active)
    """)
    try:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO workspaces (id, slug, name) VALUES (:id, 'membership', 'Membership')"
                ),
                {"id": workspace},
            )
            db.execute(
                text(
                    "INSERT INTO users (id, email, display_name) VALUES (:id, 'membership@example.com', 'Member')"
                ),
                {"id": user},
            )
            db.execute(
                text(
                    "INSERT INTO service_principals (id, name, api_key_hash) VALUES (:id, 'Member service', :hash)"
                ),
                {"id": service, "hash": "f" * 64},
            )
            role = db.scalar(text("SELECT id FROM roles WHERE name = 'viewer'"))
            valid = {
                "workspace": workspace,
                "role": role,
                "user": user,
                "service": None,
                "active": True,
            }
            db.execute(insert, valid)
            db.execute(insert, {**valid, "user": None, "service": service})
        for changed, sqlstate in [
            ({"user": None}, "23514"),
            ({"service": service}, "23514"),
            ({}, "23505"),
            ({"user": None, "service": service}, "23505"),
            ({"workspace": None}, "23502"),
            ({"role": None}, "23502"),
            ({"active": None}, "23502"),
        ]:
            with pytest.raises(IntegrityError) as refused, engine.begin() as db:
                db.execute(insert, {**valid, **changed})
            assert refused.value.orig.sqlstate == sqlstate, changed
        with engine.connect() as db:
            assert (
                db.scalar(
                    text("SELECT count(*) FROM workspace_memberships WHERE workspace_id = :id"),
                    {"id": workspace},
                )
                == 2
            )
    finally:
        engine.dispose()
