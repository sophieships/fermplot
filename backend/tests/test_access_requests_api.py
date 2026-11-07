"""Tests for the sign-up request flow: public form, admin review, invites."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.core.tokens import issue_access_token, issue_invite_token
from app.models.domain import (
    AccessRequest,
    User,
    Workspace,
)
from app.services.access_requests import (
    AccessRequestNotPendingError,
    InvalidInviteError,
    approve_access_request,
    issue_invite,
    resolve_invite,
    submit_access_request,
)
from tests.identity_doubles import FakeIdentityDB, make_user, synthetic_principal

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
    client = api_client(db=db, principal=synthetic_principal([]))
    request_id = db.tables[AccessRequest][0].id

    assert client.get("/api/access-requests").status_code == 403
    assert client.post(f"/api/access-requests/{request_id}/approve").status_code == 403
    assert client.post(f"/api/access-requests/{request_id}/decline").status_code == 403


def test_list_defaults_to_pending_newest_first(api_client):
    older = _request(email="old@example.com", created_at=datetime(2026, 8, 1, tzinfo=UTC))
    newer = _request(email="new@example.com", created_at=datetime(2026, 8, 2, tzinfo=UTC))
    declined = _request(email="no@example.com", status="declined")
    db = FakeIdentityDB(access_requests=[older, declined, newer])
    client = api_client(db=db, principal=synthetic_principal(["admin"]))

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
    client = api_client(db=db, principal=synthetic_principal(["admin"]))

    response = client.get("/api/access-requests", params={"status": status_filter})

    assert response.status_code == 200
    assert [entry["email"] for entry in response.json()["requests"]] == expected


def test_list_refuses_an_unknown_status(api_client):
    client = api_client(db=FakeIdentityDB(), principal=synthetic_principal(["admin"]))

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
        link_generation=0,
        ttl=timedelta(seconds=-1),
    )

    response = client.get("/api/auth/invite", params={"token": expired})

    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_invite"}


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


