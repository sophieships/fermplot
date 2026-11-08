"""The first-administrator bootstrap records the account and the platform grant it writes."""

import pytest

from app.db.bootstrap_admin import bootstrap_admin
from app.db.database import SessionLocal
from tests.factories.users import OPERATOR_EMAIL, OPERATOR_PASSWORD, commit_user, user_audit_rows

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("requires_postgres")]


def _bootstrap(**options):
    with SessionLocal() as db:
        return bootstrap_admin(
            db, email=OPERATOR_EMAIL, password_provider=lambda: OPERATOR_PASSWORD, **options
        )


def _identity_events() -> list[tuple[str, str, str, dict]]:
    return [
        (row.actor, row.action, row.target_id, row.after_json)
        for row in user_audit_rows()
        if not row.after_json.get("event", "").startswith("membership_")
    ]


def test_a_new_administrator_is_recorded_as_created_with_its_platform_role():
    result = _bootstrap()
    _bootstrap()

    assert _identity_events() == [
        (
            "bootstrap_admin",
            "create",
            str(result.user_id),
            {
                "email": OPERATOR_EMAIL,
                "display_name": "Platform Administrator",
                "is_active": True,
                "password_set": True,
                "platform_roles": ["admin"],
                "via": "bootstrap_admin",
            },
        )
    ]


def test_promoting_an_existing_account_records_the_platform_role_grant():
    user_id = commit_user(OPERATOR_EMAIL, password=OPERATOR_PASSWORD)

    _bootstrap(force_add=True)
    _bootstrap(force_add=True)

    assert _identity_events() == [
        (
            "bootstrap_admin",
            "update",
            str(user_id),
            {"event": "platform_role_granted", "role": "admin"},
        )
    ]
