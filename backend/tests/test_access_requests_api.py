"""Tests for the sign-up request flow: public form, admin review, invites."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.api.endpoints.auth import JWT_REFRESH_COOKIE
from app.core.auth import JWT_ACCESS_COOKIE
from app.core.passwords import verify_password
from app.core.rate_limit import limiter
from app.core.tokens import (
    TokenType,
    decode_token,
    issue_access_token,
    issue_invite_token,
    password_fingerprint,
)
from app.db.ensure_demo_workspace import DEMO_WORKSPACE_SLUG
from app.models.domain import (
    AccessRequest,
    User,
    UserRole,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from app.services.access_requests import (
    AccessRequestNotPendingError,
    InvalidInviteError,
    approve_access_request,
    issue_invite,
    resolve_invite,
    submit_access_request,
)
from tests.identity_doubles import FakeIdentityDB, ROLE_IDS
from tests.test_users_api import _principal

PASSWORD = "a-perfectly-good-password"
SENT = "app.core.mail.send_email"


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


def _user(email: str = "ada@example.com", password_hash: str | None = None) -> User:
    return User(
        id=uuid4(),
        email=email,
        display_name="Ada Lovelace",
        password_hash=password_hash,
        is_active=True,
    )


def _workspace(slug: str, name: str | None = None) -> Workspace:
    return Workspace(id=uuid4(), slug=slug, name=name or slug.title(), status="active")


@pytest.fixture(autouse=True)
def _session_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.api.endpoints.auth.workspace_has_stale_catalogue", lambda *_: False)
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "access-request-suite-secret-of-enough-length")
    monkeypatch.setenv("EMAIL_BACKEND", "console")
    monkeypatch.setenv("PUBLIC_APP_URL", "https://beta.example")
    monkeypatch.setenv("ACCESS_REQUEST_NOTIFY_TO", "admin@example.com")


@pytest.fixture(autouse=True)
def _rate_limiter_disabled():
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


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
    db = FakeIdentityDB(users=[_user()])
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


def test_approve_creates_the_account_its_workspace_and_an_invite(api_client):
    demo = _workspace(DEMO_WORKSPACE_SLUG, "Demo Lab")
    pending = _request()
    db = FakeIdentityDB(workspaces=[demo], access_requests=[pending])
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/access-requests/{pending.id}/approve", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert db.committed == 1

    [user] = db.tables[User]
    assert user.email == "ada@example.com"
    assert user.password_hash is None
    assert user.is_active is True

    new_workspaces = [w for w in db.tables[Workspace] if w is not demo]
    [workspace] = new_workspaces
    assert workspace.name == "Analytical Engines"
    assert workspace.slug == "analytical-engines"

    memberships = {m.workspace_id: m for m in db.tables[WorkspaceMembership]}
    assert memberships[workspace.id].role_id == ROLE_IDS["admin"]
    assert memberships[demo.id].role_id == ROLE_IDS["viewer"]
    assert all(m.user_id == user.id and m.is_active for m in memberships.values())
    assert db.tables[UserRole] == []

    assert pending.status == "approved"
    assert pending.user_id == user.id
    assert pending.decided_at is not None
    assert pending.decided_by_user_id is not None

    assert body["request"]["status"] == "approved"
    assert body["user"]["email"] == "ada@example.com"
    assert body["user"]["platform_roles"] == []
    created, decided, invited = db.audit_rows
    assert {row["actor"] for row in db.audit_rows} == {"caller"}
    assert {row["workspace_id"] for row in db.audit_rows} == {None}
    assert (created["action"], created["target_type"], created["target_id"]) == (
        "create",
        "user",
        str(user.id),
    )
    assert created["after_json"]["via"] == "access_request_approval"
    assert created["after_json"]["password_set"] is False
    assert (decided["action"], decided["target_type"], decided["target_id"]) == (
        "review",
        "access_request",
        str(pending.id),
    )
    assert decided["after_json"]["status"] == "approved"
    assert decided["after_json"]["user_id"] == str(user.id)
    assert decided["after_json"]["workspace_slug"] == "analytical-engines"
    assert decided["after_json"]["demo_workspace"] is True
    assert invited["after_json"]["event"] == "invite_issued"
    assert invited["target_id"] == str(user.id)
    assert {m["workspace_slug"] for m in body["user"]["memberships"]} == {
        "analytical-engines",
        DEMO_WORKSPACE_SLUG,
    }
    assert body["invite_url"].startswith("https://beta.example/invite/accept?token=")
    assert "password_hash" not in response.text

    send.assert_called_once()
    kwargs = send.call_args.kwargs
    assert kwargs["to"] == "ada@example.com"
    assert body["invite_url"] in kwargs["text"]


def test_approve_options_grant_platform_admin_and_skip_the_demo(api_client):
    demo = _workspace(DEMO_WORKSPACE_SLUG)
    pending = _request()
    db = FakeIdentityDB(workspaces=[demo], access_requests=[pending])
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True):
        response = client.post(
            f"/api/access-requests/{pending.id}/approve",
            json={
                "platform_admin": True,
                "grant_demo_workspace": False,
                "workspace_name": "Babbage Works",
            },
        )

    assert response.status_code == 200, response.text
    [user] = db.tables[User]
    [role] = db.tables[UserRole]
    assert role.user_id == user.id and role.role_id == ROLE_IDS["admin"]
    [membership] = db.tables[WorkspaceMembership]
    assert membership.workspace_id != demo.id
    [workspace] = [w for w in db.tables[Workspace] if w is not demo]
    assert workspace.name == "Babbage Works"
    assert workspace.slug == "babbage-works"
    assert response.json()["user"]["platform_roles"] == ["admin"]


def test_approve_admits_a_viewer_to_the_configured_example_workspace(
    api_client, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("DEMO_WORKSPACE_SLUG", "alpha-studies")
    example = _workspace("alpha-studies", "Alpha studies")
    unconfigured = _workspace(DEMO_WORKSPACE_SLUG)
    pending = _request()
    db = FakeIdentityDB(workspaces=[example, unconfigured], access_requests=[pending])
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True):
        approved = client.post(f"/api/access-requests/{pending.id}/approve", json={})

    assert approved.status_code == 200, approved.text
    roles = {m["workspace_slug"]: m["role"] for m in approved.json()["user"]["memberships"]}
    assert roles == {"analytical-engines": "admin", "alpha-studies": "viewer"}

    [user] = db.tables[User]
    api_client(
        db=db,
        principal=Principal(
            id=user.id, display_name=user.display_name, principal_type="user", roles=[]
        ),
    )
    upload = client.post(
        "/api/upload",
        headers={"X-Workspace-ID": str(example.id)},
        files={"file": ("run.csv", b"time,value\n0,1\n", "text/csv")},
    )
    assert upload.status_code == 403, upload.text
    assert upload.json()["detail"] == {"code": "workspace_permission_denied"}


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


def test_approve_refuses_a_request_already_decided(api_client):
    decided = _request(status="approved")
    db = FakeIdentityDB(access_requests=[decided])
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/access-requests/{decided.id}/approve")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "access_request_not_pending"}
    assert db.tables[User] == []
    assert db.committed == 0
    send.assert_not_called()


def test_approve_refuses_when_the_address_gained_an_account(api_client):
    pending = _request()
    db = FakeIdentityDB(users=[_user()], access_requests=[pending])
    client = api_client(db=db, principal=_principal(["admin"]))

    response = client.post(f"/api/access-requests/{pending.id}/approve")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "email_already_exists"}
    assert pending.status == "pending"
    assert db.rolled_back == 1


def test_approve_mints_the_invite_before_committing(monkeypatch: pytest.MonkeyPatch, api_client):
    """JWT_SECRET is checked only at start-up in jwt mode, so approval can meet a bad secret."""
    pending = _request()
    db = FakeIdentityDB(access_requests=[pending])
    def _refuse(*_args, **_kwargs):
        raise RuntimeError("JWT_SECRET must be set")

    monkeypatch.setattr("app.services.access_requests.issue_invite_token", _refuse)
    raw_client = api_client(
        db=db, principal=_principal(["admin"]), raise_server_exceptions=False
    )
    response = raw_client.post(f"/api/access-requests/{pending.id}/approve")

    assert response.status_code == 500
    assert db.committed == 0
    # The double has no transaction to undo, so flushed objects stay visible; the commit is
    # what matters.
    assert db.tables[AccessRequest][0] is pending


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


def test_approve_translates_a_concurrent_write_into_409(api_client):
    pending = _request()
    db = FakeIdentityDB(
        access_requests=[pending],
        flush_error=IntegrityError("INSERT", {}, Exception("duplicate key")),
    )
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/access-requests/{pending.id}/approve")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "access_request_conflict"}
    assert db.rolled_back == 1
    assert db.committed == 0
    send.assert_not_called()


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


def test_approve_unknown_request_is_404(api_client):
    client = api_client(db=FakeIdentityDB(), principal=_principal(["admin"]))

    response = client.post(f"/api/access-requests/{uuid4()}/approve")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "access_request_not_found"}


def test_decline_marks_the_request_and_tells_no_one(api_client):
    pending = _request()
    db = FakeIdentityDB(access_requests=[pending])
    client = api_client(db=db, principal=_principal(["admin"]))

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/access-requests/{pending.id}/decline")

    assert response.status_code == 200
    assert response.json()["request"]["status"] == "declined"
    assert pending.status == "declined"
    assert pending.decided_at is not None
    assert db.tables[User] == []
    assert db.committed == 1
    send.assert_not_called()
    [row] = db.audit_rows
    assert (row["action"], row["target_type"], row["target_id"]) == (
        "review",
        "access_request",
        str(pending.id),
    )
    assert row["before_json"] == {"status": "pending"}
    assert row["after_json"]["status"] == "declined"
    assert row["after_json"]["email"] == "ada@example.com"


def test_decline_refuses_a_request_already_decided(api_client):
    decided = _request(status="declined")
    db = FakeIdentityDB(access_requests=[decided])
    client = api_client(db=db, principal=_principal(["admin"]))

    response = client.post(f"/api/access-requests/{decided.id}/decline")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "access_request_not_pending"}


def test_invite_round_trip_resolves_the_account():
    user = _user()
    db = FakeIdentityDB(users=[user])

    invite = issue_invite(user)

    assert resolve_invite(db, invite.token) is user
    assert invite.expires_at - datetime.now(UTC) > timedelta(days=6)


def test_invite_is_refused_for_an_inactive_or_unknown_account():
    user = _user()
    invite = issue_invite(user)

    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(), invite.token)
    user.is_active = False
    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(users=[user]), invite.token)


def test_invite_is_refused_when_not_an_invite():
    user = _user()
    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(users=[user]), issue_access_token(user.id))


def test_get_invite_previews_the_account(api_client):
    user = _user()
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db)
    invite = issue_invite(user)

    response = client.get("/api/auth/invite", params={"token": invite.token})

    assert response.status_code == 200
    assert response.json() == {"email": "ada@example.com", "display_name": "Ada Lovelace"}


def test_get_invite_refuses_a_bad_token(api_client):
    user = _user()
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db)
    expired = issue_invite_token(
        user.id,
        password_fingerprint=password_fingerprint(None),
        ttl=timedelta(seconds=-1),
    )

    response = client.get("/api/auth/invite", params={"token": expired})

    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_invite"}


def test_accept_invite_sets_the_password_and_signs_in(api_client):
    user = _user()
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
    user = _user()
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
    user = _user()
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
    user = _user(password_hash="$argon2id$already-set")
    db = FakeIdentityDB(users=[user])
    client = api_client(db=db)
    stale = issue_invite_token(user.id, password_fingerprint=password_fingerprint(None))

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
    user = _user()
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
    user = _user(password_hash="$argon2id$already-set")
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
    user = _user()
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
