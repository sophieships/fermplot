"""Admin-issued invite links and the audit chain of the users writes."""

from uuid import uuid4

import pytest

from app.core.demo_access import resolve_demo_account
from app.db.database import SessionLocal
from app.services.access_requests import resolve_invite
from tests.factories.access_requests import (
    admin as admin,
    admin_client as admin_client,
    commit_workspace,
    mail as mail,
)
from tests.factories.credentials import commit_demo_account
from tests.factories.users import (
    MEMBER_PASSWORD,
    USERS,
    commit_user,
    identity_state,
    new_account,
    user_audit_rows,
    user_path,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]


def test_users_invite_reissues_and_mails_a_link(admin_client, mail):
    user_id = commit_user(password=MEMBER_PASSWORD)

    response = admin_client.post(user_path(user_id, "/invite"))

    assert response.status_code == 200, response.text
    invite_url = response.json()["invite_url"]
    assert invite_url.startswith("https://beta.example/invite/accept?token=")
    with SessionLocal() as db:
        assert resolve_invite(db, invite_url.split("token=", 1)[1]).id == user_id
    mail.assert_called_once()
    assert mail.call_args.kwargs["to"] == "ada@example.com"
    [row] = user_audit_rows()
    assert row.after_json["event"] == "invite_issued"
    assert row.after_json["expires_at"] is not None
    assert row.target_id == str(user_id)


def test_users_invite_refuses_an_inactive_account(admin_client, mail):
    user_id = commit_user(is_active=False)
    before = identity_state()

    response = admin_client.post(user_path(user_id, "/invite"))

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "user_inactive"}
    assert identity_state() == before
    mail.assert_not_called()


def test_users_invite_refuses_the_demo_account(admin_client, mail, monkeypatch):
    demo_id = commit_demo_account(monkeypatch)
    before = identity_state()

    response = admin_client.post(user_path(demo_id, "/invite"))

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "demo_account"}
    assert identity_state() == before
    mail.assert_not_called()
    with SessionLocal() as db:
        assert resolve_demo_account(db).id == demo_id


def test_users_invite_unknown_account_is_404(admin_client, mail):
    response = admin_client.post(user_path(uuid4(), "/invite"))

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "user_not_found"}
    mail.assert_not_called()


def test_creating_an_account_is_recorded_in_the_audit_chain(admin_client):
    response = admin_client.post(USERS, json=new_account())

    assert response.status_code == 201, response.text
    [row] = user_audit_rows()
    assert (row.action, row.target_type, row.target_id) == ("create", "user", response.json()["id"])
    assert row.after_json["platform_roles"] == ["scientist"]
    assert row.after_json["via"] == "admin_create"
    assert row.after_json["password_set"] is True
    assert MEMBER_PASSWORD not in str(row.after_json)


def test_membership_changes_are_recorded_in_the_audit_chain(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")

    granted = admin_client.post(
        user_path(user_id, "/memberships"), json={"workspace_id": str(workspace), "role": "scientist"}
    )
    assert granted.status_code == 200, granted.text
    revoked = admin_client.delete(user_path(user_id, f"/memberships/{workspace}"))
    assert revoked.status_code == 200, revoked.text

    grant_row, revoke_row = user_audit_rows()
    assert grant_row.after_json == {
        "event": "membership_assigned",
        "workspace_id": str(workspace),
        "role": "scientist",
    }
    assert revoke_row.after_json == {
        "event": "membership_revoked",
        "workspace_id": str(workspace),
        "role": None,
    }
    assert {row.target_id for row in (grant_row, revoke_row)} == {str(user_id)}
    assert {row.workspace_id for row in (grant_row, revoke_row)} == {None}
