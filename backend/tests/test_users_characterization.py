"""The platform-admin users writes, observed through the API and the committed database."""

from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.core.passwords import verify_password
from app.db.bootstrap_admin import DEFAULT_DISPLAY_NAME
from app.db.database import SessionLocal
from app.models.domain import Role, User
from tests.factories.access_requests import commit_workspace
from tests.factories.users import (
    MEMBER_PASSWORD,
    OPERATOR_EMAIL,
    USERS,
    commit_membership,
    commit_session,
    commit_user,
    identity_state,
    memberships,
    new_account,
    session_reasons,
    signed_in,
    user_audit_rows,
    user_path,
)
from tests.factories.users import (
    login_mode as login_mode,
)
from tests.factories.users import (
    operator as operator,
)
from tests.factories.users import (
    operator_client as operator_client,
)

pytestmark = pytest.mark.integration

INVITE_PREFIX = "https://beta.example/invite/accept?token="


def _new_audit_rows(since: int):
    return user_audit_rows()[since:]


def _drop_role(name: str) -> None:
    with SessionLocal() as db:
        db.execute(delete(Role).where(Role.name == name))
        db.commit()


def _refused(response, status_code: int, code: str) -> None:
    assert response.status_code == status_code, response.text
    assert response.json()["detail"]["code"] == code


def test_create_answers_the_account_and_records_it(operator_client):
    audited = len(user_audit_rows())

    response = operator_client.post(USERS, json=new_account(platform_roles=["scientist", "admin"]))

    assert response.status_code == 201, response.text
    body = response.json()
    assert {key: body[key] for key in ("email", "display_name", "is_active", "platform_roles")} == {
        "email": "member@example.com",
        "display_name": "New Member",
        "is_active": True,
        "platform_roles": ["admin", "scientist"],
    }
    assert body["memberships"] == []
    assert "password_hash" not in response.text and "argon2" not in response.text
    with SessionLocal() as db:
        created = db.get_one(User, body["id"])
        assert verify_password(MEMBER_PASSWORD, created.password_hash)
    [row] = _new_audit_rows(audited)
    assert (row.action, row.target_id, row.workspace_id) == ("create", body["id"], None)
    assert row.after_json["via"] == "admin_create"
    assert row.after_json["password_set"] is True
    assert sorted(row.after_json["platform_roles"]) == ["admin", "scientist"]
    assert MEMBER_PASSWORD not in str(row.after_json)


@pytest.mark.core
@pytest.mark.parametrize("caught_at", ["pre_check", "unique_index"])
def test_a_duplicate_create_is_refused_and_writes_nothing(operator_client, caught_at):
    commit_user("member@example.com")
    before = identity_state()

    with patch("app.services.users._address_taken", return_value=caught_at == "pre_check"):
        response = operator_client.post(USERS, json=new_account(email="MEMBER@example.com"))

    _refused(response, 409, "email_already_exists")
    assert identity_state() == before


def test_create_with_a_role_missing_from_the_vocabulary_writes_nothing(operator_client):
    _drop_role("scientist")
    before = identity_state()

    response = operator_client.post(USERS, json=new_account())

    _refused(response, 422, "unknown_role")
    assert identity_state() == before


def test_rename_records_before_and_after_and_keeps_sessions(operator_client):
    user_id = commit_user()
    session = commit_session(user_id)
    audited = len(user_audit_rows())

    response = operator_client.patch(user_path(user_id), json={"display_name": "Renamed"})

    assert response.status_code == 200, response.text
    assert response.json()["display_name"] == "Renamed"
    [row] = _new_audit_rows(audited)
    assert (row.action, row.target_id) == ("update", str(user_id))
    assert row.before_json["display_name"] == "Ada Lovelace"
    assert row.after_json["display_name"] == "Renamed"
    assert session_reasons(user_id) == {session: None}


def test_password_set_replaces_the_password_and_revokes_live_sessions(operator_client):
    user_id = commit_user(password=MEMBER_PASSWORD)
    live, also_live = commit_session(user_id), commit_session(user_id)
    logged_out = commit_session(user_id, revoked_reason="logout")
    other_id = commit_user("other@example.com")
    others = commit_session(other_id)
    with patch("app.core.mail.send_email", return_value=True) as send:
        operator_client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})
    token = send.call_args.kwargs["text"].split("reset-password?token=", 1)[1].split()[0]

    response = operator_client.patch(
        user_path(user_id), json={"password": "member-rotated-password"}
    )

    assert response.status_code == 200, response.text
    assert session_reasons(user_id) == {
        live: "password_changed",
        also_live: "password_changed",
        logged_out: "logout",
    }
    assert session_reasons(other_id) == {others: None}
    with SessionLocal() as db:
        assert db.get_one(User, other_id).password_hash is None
    assert (
        operator_client.get("/api/auth/password-reset", params={"token": token}).status_code == 400
    )
    login = "/api/auth/login"
    assert (
        operator_client.post(
            login, json={"email": "ada@example.com", "password": MEMBER_PASSWORD}
        ).status_code
        == 401
    )
    assert (
        operator_client.post(
            login, json={"email": "ada@example.com", "password": "member-rotated-password"}
        ).status_code
        == 200
    )


def test_an_admin_setting_their_own_password_revokes_their_own_session(operator, operator_client):
    response = operator_client.patch(
        user_path(operator.user_id), json={"password": "operator-rotated-password"}
    )

    assert response.status_code == 200, response.text
    assert set(session_reasons(operator.user_id).values()) == {"password_changed"}
    with signed_in(OPERATOR_EMAIL, "operator-rotated-password"):
        pass


def test_deactivation_revokes_sessions_and_records_the_change(operator, operator_client):
    user_id = commit_user()
    session = commit_session(user_id)
    audited = len(user_audit_rows())

    response = operator_client.patch(user_path(user_id), json={"is_active": False})

    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False
    assert session_reasons(user_id) == {session: "deactivated"}
    [row] = _new_audit_rows(audited)
    assert (row.target_type, row.target_id, row.workspace_id) == ("user", str(user_id), None)
    assert (row.principal_id, row.actor) == (operator.user_id, DEFAULT_DISPLAY_NAME)
    assert (row.before_json["is_active"], row.after_json["is_active"]) == (True, False)
    assert "password_hash" not in row.after_json
    assert response.json()["display_name"] == "Ada Lovelace"


def test_patch_of_an_unknown_user_is_not_found(operator_client):
    _refused(
        operator_client.patch(user_path(uuid4()), json={"is_active": False}), 404, "user_not_found"
    )


def test_patch_without_a_change_it_can_apply_is_invalid(operator_client):
    user_id = commit_user()
    before = identity_state()

    for body in (
        {},
        {"password": None},
        {"display_name": "Renamed", "platform_roles": ["admin"]},
    ):
        assert operator_client.patch(user_path(user_id), json=body).status_code == 422, body
    assert identity_state() == before


def _invite_rows() -> int:
    return sum(row.after_json.get("event") == "invite_issued" for row in user_audit_rows())


def test_each_invite_is_committed_before_its_email_is_sent(operator_client):
    user_id = commit_user()
    seen_committed = []

    def send(**kwargs) -> bool:
        seen_committed.append((kwargs["to"], _invite_rows()))
        return True

    with patch("app.core.mail.send_email", side_effect=send):
        first = operator_client.post(user_path(user_id, "/invite"))
        second = operator_client.post(user_path(user_id, "/invite"))

    assert first.status_code == second.status_code == 200, first.text
    assert first.json()["invite_url"].startswith(INVITE_PREFIX)
    token = second.json()["invite_url"].removeprefix(INVITE_PREFIX)
    assert operator_client.get("/api/auth/invite", params={"token": token}).status_code == 200
    assert seen_committed == [("ada@example.com", 1), ("ada@example.com", 2)]
    invites = [row for row in user_audit_rows() if row.after_json.get("event") == "invite_issued"]
    assert [row.target_id for row in invites] == [str(user_id)] * 2


def test_an_invite_that_cannot_be_issued_writes_and_sends_nothing(operator_client):
    inactive = commit_user(is_active=False)
    before = identity_state()

    with patch("app.core.mail.send_email", return_value=True) as send:
        refused = operator_client.post(user_path(inactive, "/invite"))
        unknown = operator_client.post(user_path(uuid4(), "/invite"))

    _refused(refused, 409, "user_inactive")
    _refused(unknown, 404, "user_not_found")
    assert identity_state() == before
    send.assert_not_called()


def test_grant_re_role_and_reactivation_keep_one_membership(operator_client):
    user_id = commit_user()
    workspace = commit_workspace("annex", "Annex")
    grants = user_path(user_id, "/memberships")
    audited = len(user_audit_rows())

    granted = operator_client.post(
        grants, json={"workspace_id": str(workspace), "role": "scientist"}
    )

    assert granted.status_code == 200, granted.text
    assert granted.json()["memberships"] == [
        {
            "workspace_id": str(workspace),
            "workspace_slug": "annex",
            "workspace_name": "Annex",
            "role": "scientist",
            "is_active": True,
        }
    ]
    [row] = _new_audit_rows(audited)
    assert (row.target_id, row.workspace_id) == (str(user_id), None)
    assert row.after_json == {
        "event": "membership_assigned",
        "workspace_id": str(workspace),
        "role": "scientist",
    }
    assert (
        operator_client.post(
            grants, json={"workspace_id": str(workspace), "role": "admin"}
        ).status_code
        == 200
    )
    assert memberships(user_id) == {workspace: ("admin", True)}
    assert (
        operator_client.delete(user_path(user_id, f"/memberships/{workspace}")).status_code == 200
    )
    assert (
        operator_client.post(
            grants, json={"workspace_id": str(workspace), "role": "viewer"}
        ).status_code
        == 200
    )
    assert memberships(user_id) == {workspace: ("viewer", True)}


def test_a_membership_change_that_cannot_be_applied_writes_nothing(operator_client):
    user_id = commit_user()
    workspace = commit_workspace("annex", "Annex")
    grants = user_path(user_id, "/memberships")
    _drop_role("viewer")
    before = identity_state()

    unknown = operator_client.post(grants, json={"workspace_id": str(uuid4()), "role": "viewer"})
    roleless = operator_client.post(grants, json={"workspace_id": str(workspace), "role": "viewer"})
    never_granted = operator_client.delete(f"{grants}/{workspace}")

    _refused(unknown, 404, "workspace_not_found")
    _refused(roleless, 422, "unknown_role")
    _refused(never_granted, 404, "membership_not_found")
    assert identity_state() == before


def test_revoke_keeps_the_row_inactive_and_answers_again(operator_client):
    user_id = commit_user()
    workspace = commit_workspace("annex", "Annex")
    commit_membership(user_id, workspace, "scientist")
    revoke = user_path(user_id, f"/memberships/{workspace}")
    audited = len(user_audit_rows())

    first = operator_client.delete(revoke)

    assert first.status_code == 200, first.text
    assert first.json()["memberships"][0]["is_active"] is False
    [row] = _new_audit_rows(audited)
    assert (row.target_id, row.workspace_id) == (str(user_id), None)
    assert row.after_json == {
        "event": "membership_revoked",
        "workspace_id": str(workspace),
        "role": None,
    }
    assert operator_client.delete(revoke).status_code == 200
    assert memberships(user_id) == {workspace: ("scientist", False)}


def test_a_non_admin_cannot_write(operator):
    member = commit_user("member@example.com", password=MEMBER_PASSWORD)
    target = commit_user()
    workspace = operator.workspace_id

    with signed_in("member@example.com", MEMBER_PASSWORD) as client:
        before = identity_state()
        responses = [
            client.post(USERS, json=new_account(email="other@example.com")),
            client.patch(user_path(target), json={"display_name": "Renamed"}),
            client.post(user_path(target, "/invite")),
            client.post(
                user_path(target, "/memberships"),
                json={"workspace_id": str(workspace), "role": "viewer"},
            ),
            client.delete(user_path(member, f"/memberships/{workspace}")),
        ]

    for response in responses:
        _refused(response, 403, "platform_admin_required")
    assert identity_state() == before
