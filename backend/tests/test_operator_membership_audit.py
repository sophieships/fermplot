"""Operator commands record each membership they grant in the audit chain."""

import pytest
from sqlalchemy import update

from app.db.bootstrap_admin import bootstrap_admin
from app.db.database import SessionLocal
from app.db.ensure_demo_user import DemoUserError, ensure_demo_user
from app.db.ensure_demo_workspace import ensure_demo_workspace
from app.models.domain import WorkspaceMembership
from tests.factories.users import OPERATOR_EMAIL, OPERATOR_PASSWORD, user_audit_rows

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("requires_postgres")]

DEMO_EMAIL = "demo@example.com"


def _membership_events(actor: str) -> list[tuple[str, dict]]:
    return [
        (row.target_id, row.after_json)
        for row in user_audit_rows()
        if row.actor == actor and row.after_json.get("event", "").startswith("membership_")
    ]


def _assigned(workspace_id, role: str) -> dict:
    return {"event": "membership_assigned", "workspace_id": str(workspace_id), "role": role}


def _bootstrap(db):
    return bootstrap_admin(db, email=OPERATOR_EMAIL, password_provider=lambda: OPERATOR_PASSWORD)


def test_bootstrap_records_the_admin_membership_once():
    with SessionLocal() as db:
        first = _bootstrap(db)
        _bootstrap(db)

    assert _membership_events("bootstrap_admin") == [
        (str(first.user_id), _assigned(first.workspace_id, "admin"))
    ]


def test_ensure_demo_workspace_records_a_grant_and_a_repair():
    with SessionLocal() as db:
        operator = _bootstrap(db)
        granted = ensure_demo_workspace(db, email=OPERATOR_EMAIL)
        db.execute(
            update(WorkspaceMembership)
            .where(
                WorkspaceMembership.user_id == operator.user_id,
                WorkspaceMembership.workspace_id == granted.workspace_id,
            )
            .values(is_active=False)
        )
        db.commit()
        ensure_demo_workspace(db, email=OPERATOR_EMAIL)
        ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    assert _membership_events("ensure_demo_workspace") == 2 * [
        (str(operator.user_id), _assigned(granted.workspace_id, "admin"))
    ]


def test_ensure_demo_user_records_the_viewer_membership():
    with SessionLocal() as db:
        _bootstrap(db)
        workspace = ensure_demo_workspace(db, email=OPERATOR_EMAIL)
        demo = ensure_demo_user(db, email=DEMO_EMAIL)
        ensure_demo_user(db, email=DEMO_EMAIL)

    assert _membership_events("ensure_demo_user") == [
        (str(demo.user_id), _assigned(workspace.workspace_id, "viewer"))
    ]


def test_a_refused_demo_account_records_nothing():
    with SessionLocal() as db:
        _bootstrap(db)
        ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    with SessionLocal() as db, pytest.raises(DemoUserError, match="has a password"):
        ensure_demo_user(db, email=OPERATOR_EMAIL)

    assert _membership_events("ensure_demo_user") == []
