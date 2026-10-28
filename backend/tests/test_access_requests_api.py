"""Tests for the sign-up request flow: public form, admin review, invites."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.api.endpoints.auth import JWT_REFRESH_COOKIE
from app.core.auth import JWT_ACCESS_COOKIE
from app.core.passwords import verify_password
from app.core.tokens import TokenType, decode_token, issue_access_token, issue_invite_token
from app.models.domain import (
    AccessRequest,
    User,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.services.access_requests import (
    AccessRequestNotPendingError,
    InvalidInviteError,
    approve_access_request,
    issue_invite,
    resolve_invite,
    submit_access_request,
)
from tests.identity_doubles import FakeIdentityDB, ROLE_IDS, make_user
from tests.test_users_api import _principal

pytestmark = pytest.mark.usefixtures("jwt_session_mode")

PASSWORD = "a-perfectly-good-password"
SENT = "app.core.mail.send_email"
NO_PASSWORD_FINGERPRINT = "e3b0c44298fc1c14"


def _request(
    email: str = "ada@example.com",
    status: str = "pending",
    organization: str | None = "Analytical Engines",
    created_at: datetime | None = None,
) -> AccessRequest:
    return AccessRequest(
        id=uuid4(),
        email=email,
        display_name="Ada Lovelace",
        organization=organization,
        reason="Evaluating for our lab",
        status=status,
        created_at=created_at or datetime.now(UTC),
    )


def _workspace(slug: str, name: str | None = None) -> Workspace:
    return Workspace(id=uuid4(), slug=slug, name=name or slug.title(), status="active")


def test_request_access_records_a_row_and_notifies_the_administrator(api_client):
    db = FakeIdentityDB()
    client = api_client(db=db)

    with patch(SENT, return_value=True) as send:
        response = client.post(
            "/api/auth/request-access",
            json={
                "email": "  Ada@Example.COM ",
                "display_name": " Ada Lovelace ",
                "organization": "Analytical Engines",
                "reason": "Evaluating for our lab",
            },
        )

    assert response.status_code == 202
    assert response.json() == {"status": "received"}
    assert db.committed == 1
    [row] = db.tables[AccessRequest]
    assert row.email == "ada@example.com"
    assert row.display_name == "Ada Lovelace"
    assert row.status == "pending"
    assert row.created_at is not None
    send.assert_called_once()
    kwargs = send.call_args.kwargs
    assert kwargs["to"] == "admin@example.com"
    assert "Ada Lovelace" in kwargs["subject"]
    assert "https://beta.example/admin/access-requests" in kwargs["text"]


def test_request_access_for_a_pending_address_is_a_silent_no_op(api_client):
    existing = _request()
    db = FakeIdentityDB(access_requests=[existing])
    client = api_client(db=db)

    with patch(SENT, return_value=True) as send:
        response = client.post(
            "/api/auth/request-access",
            json={"email": "ada@example.com", "display_name": "Ada"},
        )

    assert response.status_code == 202
    assert db.tables[AccessRequest] == [existing]
    send.assert_not_called()


def test_request_access_for_an_existing_account_is_a_silent_no_op(api_client):
    db = FakeIdentityDB(users=[make_user()])
    client = api_client(db=db)

    with patch(SENT, return_value=True) as send:
        response = client.post(
            "/api/auth/request-access",
            json={"email": "ada@example.com", "display_name": "Ada"},
        )

    assert response.status_code == 202
    assert db.tables[AccessRequest] == []
    send.assert_not_called()


def test_request_access_after_a_decline_opens_a_new_request(api_client):
    db = FakeIdentityDB(access_requests=[_request(status="declined")])
    client = api_client(db=db)

    with patch(SENT, return_value=True):
        response = client.post(
            "/api/auth/request-access",
            json={"email": "ada@example.com", "display_name": "Ada"},
        )

    assert response.status_code == 202
    assert [row.status for row in db.tables[AccessRequest]] == ["declined", "pending"]


def test_request_access_survives_a_failed_notification(api_client):
    db = FakeIdentityDB()
    client = api_client(db=db)

    # send_email never raises itself; breaking that contract proves the request was recorded first.
    with patch(SENT, return_value=False):
        response = client.post(
            "/api/auth/request-access",
            json={"email": "ada@example.com", "display_name": "Ada"},
        )

    assert response.status_code == 202
    assert len(db.tables[AccessRequest]) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "display_name": "Ada"},
        {"email": "ada@example.com", "display_name": "   "},
        {"email": "ada@example.com", "display_name": "Ada", "extra": "field"},
        {"email": "ada@example.com"},
    ],
)
def test_request_access_refuses_a_malformed_body(api_client, payload: dict):
    db = FakeIdentityDB()
    client = api_client(db=db)

    with patch(SENT, return_value=True) as send:
        response = client.post("/api/auth/request-access", json=payload)

    assert response.status_code == 422
    assert db.tables[AccessRequest] == []
    send.assert_not_called()


def test_request_access_strips_blank_optional_fields_to_null():
    db = FakeIdentityDB()

    row = submit_access_request(
        db,
        email="ada@example.com",
        display_name="Ada",
        organization=None,
        reason=None,
    )

    assert row is not None
    assert row.organization is None
    assert row.reason is None


def test_review_routes_require_a_platform_admin(api_client):
    db = FakeIdentityDB(access_requests=[_request()])
    client = api_client(db=db, principal=_principal([]))
    request_id = db.tables[AccessRequest][0].id

    assert client.get("/api/access-requests").status_code == 403
    assert client.post(f"/api/access-requests/{request_id}/approve").status_code == 403
    assert client.post(f"/api/access-requests/{request_id}/decline").status_code == 403


def test_list_defaults_to_pending_newest_first(api_client):
    older = _request(email="old@example.com", created_at=datetime(2026, 8, 1, tzinfo=UTC))
    newer = _request(email="new@example.com", created_at=datetime(2026, 8, 2, tzinfo=UTC))
    declined = _request(email="no@example.com", status="declined")
    db = FakeIdentityDB(access_requests=[older, declined, newer])
    client = api_client(db=db, principal=_principal(["admin"]))

    response = client.get("/api/access-requests")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [entry["email"] for entry in body["requests"]] == [
        "new@example.com",
        "old@example.com",
    ]
    entry = body["requests"][0]
    assert entry["status"] == "pending"
    assert entry["organization"] == "Analytical Engines"
    assert entry["decided_at"] is None
    assert entry["user_id"] is None


@pytest.mark.parametrize(
    ("status_filter", "expected"),
    [
        ("declined", ["no@example.com"]),
        ("all", ["no@example.com", "ada@example.com"]),
    ],
)
def test_list_honours_the_status_filter(api_client, status_filter: str, expected: list):
    db = FakeIdentityDB(
        access_requests=[
            _request(created_at=datetime(2026, 8, 1, tzinfo=UTC)),
            _request(
                email="no@example.com",
                status="declined",
                created_at=datetime(2026, 8, 2, tzinfo=UTC),
            ),
        ]
    )
    client = api_client(db=db, principal=_principal(["admin"]))

    response = client.get("/api/access-requests", params={"status": status_filter})

    assert response.status_code == 200
    assert [entry["email"] for entry in response.json()["requests"]] == expected


def test_list_refuses_an_unknown_status(api_client):
    client = api_client(db=FakeIdentityDB(), principal=_principal(["admin"]))

    assert client.get("/api/access-requests", params={"status": "bogus"}).status_code == 422





def test_approve_without_an_organization_names_the_workspace_after_the_person():
    db = FakeIdentityDB()
    pending = _request(organization=None)
    db.tables[AccessRequest].append(pending)

    result = approve_access_request(
        db,
        pending,
        decided_by=uuid4(),
        platform_admin=False,
        grant_demo_workspace=True,
        workspace_name=None,
    )

    assert result.workspace.name == "Ada Lovelace's Lab"
    assert result.workspace.slug == "ada-lovelace-s-lab"
    assert result.demo_workspace is None


def test_approve_deduplicates_the_workspace_slug():
    db = FakeIdentityDB(
        workspaces=[_workspace("analytical-engines"), _workspace("analytical-engines-2")]
    )
    pending = _request()
    db.tables[AccessRequest].append(pending)

    result = approve_access_request(
        db,
        pending,
        decided_by=uuid4(),
        platform_admin=False,
        grant_demo_workspace=False,
        workspace_name=None,
    )

    assert result.workspace.slug == "analytical-engines-3"





def test_approve_truncates_a_fallback_workspace_name_to_the_column():
    db = FakeIdentityDB()
    pending = _request(organization=None)
    pending.display_name = "A" * 255
    db.tables[AccessRequest].append(pending)

    result = approve_access_request(
        db,
        pending,
        decided_by=uuid4(),
        platform_admin=False,
        grant_demo_workspace=False,
        workspace_name=None,
    )

    assert len(result.workspace.name) == 255
    assert result.workspace.name.endswith("'s Lab")
    assert len(result.workspace.slug) <= 80



def test_concurrent_decisions_cannot_both_win():
    db = FakeIdentityDB()
    seen = _request()
    db.tables[AccessRequest].append(seen)
    other = _request(status="approved")
    other.id = seen.id
    db.tables[AccessRequest][0] = other

    with pytest.raises(AccessRequestNotPendingError, match="concurrently"):
        approve_access_request(
            db,
            seen,
            decided_by=uuid4(),
            platform_admin=False,
            grant_demo_workspace=False,
            workspace_name=None,
        )
    assert db.tables[User] == []
    assert seen.status == "pending"





def test_invite_round_trip_resolves_the_account():
    user = make_user()
    db = FakeIdentityDB(users=[user])

    invite = issue_invite(user)

    assert resolve_invite(db, invite.token) is user
    assert invite.expires_at - datetime.now(UTC) > timedelta(days=6)


def test_invite_is_refused_for_an_inactive_or_unknown_account():
    user = make_user()
    invite = issue_invite(user)

    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(), invite.token)
    user.is_active = False
    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(users=[user]), invite.token)


def test_invite_is_refused_when_not_an_invite():
    user = make_user()
    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(users=[user]), issue_access_token(user.id))


def test_get_invite_previews_the_account(api_client):
    user = make_user()
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db)
    invite = issue_invite(user)

    response = client.get("/api/auth/invite", params={"token": invite.token})

    assert response.status_code == 200
    assert response.json() == {"email": "ada@example.com", "display_name": "Ada Lovelace"}


def test_get_invite_refuses_a_bad_token(api_client):
    user = make_user()
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db)
    expired = issue_invite_token(
        user.id,
        password_fingerprint=NO_PASSWORD_FINGERPRINT,
        ttl=timedelta(seconds=-1),
    )

    response = client.get("/api/auth/invite", params={"token": expired})

    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_invite"}


def test_accept_invite_sets_the_password_and_signs_in(api_client):
    user = make_user()
    workspace = _workspace("lab")
    db = FakeIdentityDB(
        users=[user],
        workspaces=[workspace],
        memberships=[
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=workspace.id,
                user_id=user.id,
                role_id=ROLE_IDS["admin"],
                is_active=True,
            )
        ],
    )
    client = api_client(db=db)
    invite = issue_invite(user)

    response = client.post(
        "/api/auth/accept-invite",
        json={"token": invite.token, "password": PASSWORD},
    )

    assert response.status_code == 200, response.text
    assert verify_password(PASSWORD, user.password_hash)
    assert db.committed == 1
    [row] = db.audit_rows
    assert row["actor"] == "Ada Lovelace"
    assert (row["action"], row["target_type"], row["target_id"]) == (
        "update",
        "user",
        str(user.id),
    )
    assert row["after_json"]["event"] == "invite_accepted"
    assert row["after_json"]["password_set"] is True
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["email"] == "ada@example.com"
    assert body["active_workspace"]["slug"] == "lab"
    assert JWT_ACCESS_COOKIE in response.cookies
    assert JWT_REFRESH_COOKIE in response.cookies

    second = client.post(
        "/api/auth/accept-invite",
        json={"token": invite.token, "password": PASSWORD},
    )
    assert second.status_code == 400
    assert second.json()["detail"] == {"code": "invalid_invite"}


def test_accept_invite_starts_a_session_and_closes_any_older_one(api_client):
    user = make_user()
    stale = UserSession(id=uuid4(), user_id=user.id, current_token_id="stale")
    db = FakeIdentityDB(users=[user])
    db.tables[UserSession] = [stale]
    client = api_client(db=db)
    invite = issue_invite(user)

    response = client.post(
        "/api/auth/accept-invite",
        json={"token": invite.token, "password": PASSWORD},
    )

    assert response.status_code == 200, response.text
    assert stale.revoked_reason == "password_changed"
    live = [s for s in db.tables[UserSession] if s.revoked_at is None]
    [session] = live
    assert session.user_id == user.id
    claims = decode_token(response.cookies[JWT_REFRESH_COOKIE], TokenType.REFRESH)
    assert claims.session_id == session.id
    assert claims.token_id == session.current_token_id


def test_accept_invite_refuses_a_weak_password_and_keeps_the_invite_usable(api_client):
    user = make_user()
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db)
    invite = issue_invite(user)

    response = client.post(
        "/api/auth/accept-invite",
        json={"token": invite.token, "password": "short"},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "password_policy"
    assert user.password_hash is None
    assert db.committed == 0
    assert client.get("/api/auth/invite", params={"token": invite.token}).status_code == 200


def test_accept_invite_refuses_a_used_token(api_client):
    user = make_user(password_hash="$argon2id$already-set")
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db)
    stale = issue_invite_token(user.id, password_fingerprint=NO_PASSWORD_FINGERPRINT)

    response = client.post(
        "/api/auth/accept-invite",
        json={"token": stale, "password": PASSWORD},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_invite"}
    assert user.password_hash == "$argon2id$already-set"


def test_invite_routes_need_session_mode(api_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", "0" * 64)
    user = make_user()
    client = api_client(db=FakeIdentityDB(users=[user]))
    invite = issue_invite(user)

    assert client.get("/api/auth/invite", params={"token": invite.token}).status_code == 503
    assert (
        client.post(
            "/api/auth/accept-invite", json={"token": invite.token, "password": PASSWORD}
        ).status_code
        == 503
    )


def test_users_invite_reissues_and_mails_a_link(api_client):
    user = make_user(password_hash="$argon2id$already-set")
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/users/{user.id}/invite")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["invite_url"].startswith("https://beta.example/invite/accept?token=")
    token = body["invite_url"].split("token=", 1)[1]
    assert resolve_invite(db, token) is user
    send.assert_called_once()
    assert send.call_args.kwargs["to"] == "ada@example.com"
    [row] = db.audit_rows
    assert row["after_json"]["event"] == "invite_issued"
    assert row["after_json"]["expires_at"] is not None
    assert row["target_id"] == str(user.id)
    assert db.committed == 1


def test_users_invite_refuses_an_inactive_account(api_client):
    user = make_user()
    user.is_active = False
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/users/{user.id}/invite")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "user_inactive"}
    send.assert_not_called()


def test_users_invite_unknown_account_is_404(api_client):
    client = api_client(db=FakeIdentityDB(), principal=_principal(["admin"]))

    response = client.post(f"/api/users/{uuid4()}/invite")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "user_not_found"}
