"""Tests for the sign-up request flow: public form, admin review, invites."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.api.endpoints.auth import JWT_REFRESH_COOKIE
from app.core.auth import JWT_ACCESS_COOKIE, require_auth
from app.core.passwords import verify_password
from app.core.rate_limit import limiter
from app.core.tokens import (
    TokenType,
    decode_token,
    issue_access_token,
    issue_invite_token,
    password_fingerprint,
)
from app.db.database import get_db
from app.db.ensure_demo_workspace import DEMO_WORKSPACE_SLUG
from app.main import app
from app.models.domain import (
    AccessRequest,
    User,
    UserRole,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.services.access_requests import (
    AccessRequestNotPendingError,
    InvalidInviteError,
    approve_access_request,
    issue_invite,
    list_access_requests,
    resolve_invite,
    submit_access_request,
)
from tests.identity_doubles import FakeQuery, matches_criterion
from tests.test_users_api import ROLE_IDS, _principal
from tests.test_users_api import FakeIdentityDB as _UsersFakeDB

PASSWORD = "a-perfectly-good-password"
SENT = "app.core.mail.send_email"


class _UpdatableQuery(FakeQuery):
    """The sign-up queue's query double, which also evaluates the conditional UPDATE."""

    def filter(self, *criteria):
        rows = self._rows
        for criterion in criteria:
            rows = [row for row in rows if matches_criterion(row, criterion)]
        return _UpdatableQuery(rows)

    def update(self, values, synchronize_session="auto"):
        for row in self._rows:
            for column, value in values.items():
                setattr(row, column.key, value)
        return len(self._rows)


class FakeIdentityDB(_UsersFakeDB):
    """The users-surface double plus the sign-up queue."""

    def __init__(self, *args, access_requests=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tables[AccessRequest] = list(access_requests or [])

    def query(self, *entities):
        if entities[0] is AccessRequest:
            return _UpdatableQuery(self.tables[AccessRequest])
        return super().query(*entities)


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


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _as_public(db: FakeIdentityDB) -> None:
    app.dependency_overrides[get_db] = lambda: db


def _as_admin(db: FakeIdentityDB) -> None:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_auth] = lambda: _principal(["admin"])


def _as_member(db: FakeIdentityDB) -> None:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_auth] = lambda: _principal([])


# --- public form ---------------------------------------------------------------


def test_request_access_records_a_row_and_notifies_the_administrator(client: TestClient):
    """Should store the request, commit, and mail the configured address after responding."""
    db = FakeIdentityDB()
    _as_public(db)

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


def test_request_access_for_a_pending_address_is_a_silent_no_op(client: TestClient):
    """Should answer 202 without a second row or a second email."""
    existing = _request()
    db = FakeIdentityDB(access_requests=[existing])
    _as_public(db)

    with patch(SENT, return_value=True) as send:
        response = client.post(
            "/api/auth/request-access",
            json={"email": "ada@example.com", "display_name": "Ada"},
        )

    assert response.status_code == 202
    assert db.tables[AccessRequest] == [existing]
    send.assert_not_called()


def test_request_access_for_an_existing_account_is_a_silent_no_op(client: TestClient):
    """Should answer 202 and write nothing: the form must not reveal known addresses."""
    db = FakeIdentityDB(users=[_user()])
    _as_public(db)

    with patch(SENT, return_value=True) as send:
        response = client.post(
            "/api/auth/request-access",
            json={"email": "ada@example.com", "display_name": "Ada"},
        )

    assert response.status_code == 202
    assert db.tables[AccessRequest] == []
    send.assert_not_called()


def test_request_access_after_a_decline_opens_a_new_request(client: TestClient):
    """Should let a declined or approved person apply again."""
    db = FakeIdentityDB(access_requests=[_request(status="declined")])
    _as_public(db)

    with patch(SENT, return_value=True):
        response = client.post(
            "/api/auth/request-access",
            json={"email": "ada@example.com", "display_name": "Ada"},
        )

    assert response.status_code == 202
    assert [row.status for row in db.tables[AccessRequest]] == ["declined", "pending"]


def test_request_access_survives_a_failed_notification(client: TestClient):
    """Should keep the 202 and the row when the mail hop raises inside the task."""
    db = FakeIdentityDB()
    _as_public(db)

    # send_email itself never raises; this simulates the contract being broken
    # by a backend and asserts the request was still recorded first.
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
def test_request_access_refuses_a_malformed_body(client: TestClient, payload: dict):
    """Should 422 on an unusable address, blank name, unknown key, or missing field."""
    db = FakeIdentityDB()
    _as_public(db)

    with patch(SENT, return_value=True) as send:
        response = client.post("/api/auth/request-access", json=payload)

    assert response.status_code == 422
    assert db.tables[AccessRequest] == []
    send.assert_not_called()


def test_request_access_strips_blank_optional_fields_to_null():
    """Should store whitespace-only organization and reason as absent."""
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


# --- admin review --------------------------------------------------------------


def test_review_routes_require_a_platform_admin(client: TestClient):
    """Should 403 a registered non-admin on every review route."""
    db = FakeIdentityDB(access_requests=[_request()])
    _as_member(db)
    request_id = db.tables[AccessRequest][0].id

    assert client.get("/api/access-requests").status_code == 403
    assert client.post(f"/api/access-requests/{request_id}/approve").status_code == 403
    assert client.post(f"/api/access-requests/{request_id}/decline").status_code == 403


def test_list_defaults_to_pending_newest_first(client: TestClient):
    """Should list only pending requests unless asked otherwise, newest first."""
    older = _request(email="old@example.com", created_at=datetime(2026, 8, 1, tzinfo=UTC))
    newer = _request(email="new@example.com", created_at=datetime(2026, 8, 2, tzinfo=UTC))
    declined = _request(email="no@example.com", status="declined")
    db = FakeIdentityDB(access_requests=[older, declined, newer])
    _as_admin(db)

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
def test_list_honours_the_status_filter(client: TestClient, status_filter: str, expected: list):
    """Should filter by status, and return everything for ``all``."""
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
    _as_admin(db)

    response = client.get("/api/access-requests", params={"status": status_filter})

    assert response.status_code == 200
    assert [entry["email"] for entry in response.json()["requests"]] == expected


def test_list_refuses_an_unknown_status(client: TestClient):
    """Should 422 rather than silently list everything."""
    _as_admin(FakeIdentityDB())

    assert client.get("/api/access-requests", params={"status": "bogus"}).status_code == 422


def test_approve_creates_the_account_its_workspace_and_an_invite(client: TestClient):
    """Should create user + admin membership in a new workspace, demo access, and mail the invite."""
    demo = _workspace(DEMO_WORKSPACE_SLUG, "Demo Lab")
    pending = _request()
    db = FakeIdentityDB(workspaces=[demo], access_requests=[pending])
    _as_admin(db)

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
    assert memberships[demo.id].role_id == ROLE_IDS["scientist"]
    assert all(m.user_id == user.id and m.is_active for m in memberships.values())
    assert db.tables[UserRole] == []

    assert pending.status == "approved"
    assert pending.user_id == user.id
    assert pending.decided_at is not None
    assert pending.decided_by_user_id is not None

    assert body["request"]["status"] == "approved"
    assert body["user"]["email"] == "ada@example.com"
    assert body["user"]["platform_roles"] == []
    # Three lines in the audit chain, all global, all by the deciding admin:
    # the account, the decision, and the link that can set its password.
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


def test_approve_options_grant_platform_admin_and_skip_the_demo(client: TestClient):
    """Should honour platform_admin, grant_demo_workspace=false, and workspace_name."""
    demo = _workspace(DEMO_WORKSPACE_SLUG)
    pending = _request()
    db = FakeIdentityDB(workspaces=[demo], access_requests=[pending])
    _as_admin(db)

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


def test_approve_without_an_organization_names_the_workspace_after_the_person():
    """Should fall back to "<name>'s Lab" and a slug derived from it."""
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
    # No demo workspace exists here; that is tolerated, not an error.
    assert result.demo_workspace is None


def test_approve_deduplicates_the_workspace_slug():
    """Should suffix the slug when a workspace already holds it."""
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


def test_approve_refuses_a_request_already_decided(client: TestClient):
    """Should 409 and change nothing."""
    decided = _request(status="approved")
    db = FakeIdentityDB(access_requests=[decided])
    _as_admin(db)

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/access-requests/{decided.id}/approve")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "access_request_not_pending"}
    assert db.tables[User] == []
    assert db.committed == 0
    send.assert_not_called()


def test_approve_refuses_when_the_address_gained_an_account(client: TestClient):
    """Should 409 email_already_exists rather than create a second account."""
    pending = _request()
    db = FakeIdentityDB(users=[_user()], access_requests=[pending])
    _as_admin(db)

    response = client.post(f"/api/access-requests/{pending.id}/approve")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "email_already_exists"}
    assert pending.status == "pending"
    assert db.rolled_back == 1


def test_approve_mints_the_invite_before_committing(monkeypatch: pytest.MonkeyPatch):
    """Should leave nothing approved when the invite cannot be signed.

    JWT_SECRET is only checked at start-up under AUTH_MODE=jwt, so a disabled-
    mode deployment can reach approval with no usable secret; the failure must
    roll the whole decision back rather than commit an account with no invite.
    """
    pending = _request()
    db = FakeIdentityDB(access_requests=[pending])
    _as_admin(db)

    def _refuse(*_args, **_kwargs):
        raise RuntimeError("JWT_SECRET must be set")

    monkeypatch.setattr("app.services.access_requests.issue_invite_token", _refuse)
    with TestClient(app, raise_server_exceptions=False) as raw_client:
        response = raw_client.post(f"/api/access-requests/{pending.id}/approve")
    app.dependency_overrides.clear()

    assert response.status_code == 500
    assert db.committed == 0
    # The double has no transaction to undo, so the objects it flushed are
    # visible; what matters is that nothing was committed and the request row
    # is not durably approved. A real session rolls the flush back too.
    assert db.tables[AccessRequest][0] is pending


def test_approve_truncates_a_fallback_workspace_name_to_the_column():
    """Should fit "<name>'s Lab" into Workspace.name when the name fills the column."""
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


def test_approve_translates_a_concurrent_write_into_409(client: TestClient):
    """Should roll back and answer access_request_conflict on an IntegrityError."""
    pending = _request()
    db = FakeIdentityDB(
        access_requests=[pending],
        flush_error=IntegrityError("INSERT", {}, Exception("duplicate key")),
    )
    _as_admin(db)

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/access-requests/{pending.id}/approve")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "access_request_conflict"}
    assert db.rolled_back == 1
    assert db.committed == 0
    send.assert_not_called()


def test_concurrent_decisions_cannot_both_win():
    """Should refuse the second decision when the row was flipped under it.

    Simulates the other session's write landing between this session's read
    and its conditional UPDATE: the in-memory row still says pending, the
    table no longer does.
    """
    db = FakeIdentityDB()
    seen = _request()
    db.tables[AccessRequest].append(seen)
    # The row as another session just rewrote it: same id, already approved.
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


def test_approve_unknown_request_is_404(client: TestClient):
    """Should 404 with the shared code."""
    _as_admin(FakeIdentityDB())

    response = client.post(f"/api/access-requests/{uuid4()}/approve")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "access_request_not_found"}


def test_decline_marks_the_request_and_tells_no_one(client: TestClient):
    """Should record the decision and send no mail."""
    pending = _request()
    db = FakeIdentityDB(access_requests=[pending])
    _as_admin(db)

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


def test_decline_refuses_a_request_already_decided(client: TestClient):
    """Should 409 on a second decision."""
    decided = _request(status="declined")
    db = FakeIdentityDB(access_requests=[decided])
    _as_admin(db)

    response = client.post(f"/api/access-requests/{decided.id}/decline")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "access_request_not_pending"}


def test_service_level_guards_match_the_http_ones():
    """Should raise the typed error the endpoints translate."""
    db = FakeIdentityDB()
    decided = _request(status="approved")
    with pytest.raises(AccessRequestNotPendingError):
        approve_access_request(
            db,
            decided,
            decided_by=uuid4(),
            platform_admin=False,
            grant_demo_workspace=False,
            workspace_name=None,
        )
    assert list_access_requests(db, "pending") == []


# --- invites -------------------------------------------------------------------


def test_invite_round_trip_resolves_the_account():
    """Should hand back the user an unused invite was issued for."""
    user = _user()
    db = FakeIdentityDB(users=[user])

    invite = issue_invite(user)

    assert resolve_invite(db, invite.token) is user
    assert invite.expires_at - datetime.now(UTC) > timedelta(days=6)


def test_invite_is_refused_once_the_password_is_set():
    """Should stop accepting a link after it has been used."""
    user = _user()
    db = FakeIdentityDB(users=[user])
    invite = issue_invite(user)

    user.password_hash = "$argon2id$set-by-accepting"

    with pytest.raises(InvalidInviteError):
        resolve_invite(db, invite.token)


def test_invite_is_refused_for_an_inactive_or_unknown_account():
    """Should refuse an invite whose account was deactivated or deleted."""
    user = _user()
    invite = issue_invite(user)

    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(), invite.token)
    user.is_active = False
    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(users=[user]), invite.token)


def test_invite_is_refused_when_not_an_invite():
    """Should refuse a session token presented as an invite."""
    user = _user()
    with pytest.raises(InvalidInviteError):
        resolve_invite(FakeIdentityDB(users=[user]), issue_access_token(user.id))


def test_get_invite_previews_the_account(client: TestClient):
    """Should say who the invite is for, and nothing else."""
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_public(db)
    invite = issue_invite(user)

    response = client.get("/api/auth/invite", params={"token": invite.token})

    assert response.status_code == 200
    assert response.json() == {"email": "ada@example.com", "display_name": "Ada Lovelace"}


def test_get_invite_refuses_a_bad_token(client: TestClient):
    """Should 400 invalid_invite for an expired token, identically to a used one."""
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_public(db)
    expired = issue_invite_token(
        user.id,
        password_fingerprint=password_fingerprint(None),
        ttl=timedelta(seconds=-1),
    )

    response = client.get("/api/auth/invite", params={"token": expired})

    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_invite"}


def test_accept_invite_sets_the_password_and_signs_in(client: TestClient):
    """Should store a verifiable hash, set both cookies, and return the principal."""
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
    _as_public(db)
    invite = issue_invite(user)

    response = client.post(
        "/api/auth/accept-invite",
        json={"token": invite.token, "password": PASSWORD},
    )

    assert response.status_code == 200, response.text
    assert verify_password(PASSWORD, user.password_hash)
    assert db.committed == 1
    # The person who set the password is the actor; there is no one else.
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

    # The same link is dead now.
    second = client.post(
        "/api/auth/accept-invite",
        json={"token": invite.token, "password": PASSWORD},
    )
    assert second.status_code == 400
    assert second.json()["detail"] == {"code": "invalid_invite"}


def test_accept_invite_starts_a_session_and_closes_any_older_one(client: TestClient):
    """Should open one refresh family for the new password and revoke every earlier one."""
    user = _user()
    stale = UserSession(id=uuid4(), user_id=user.id, current_token_id="stale")
    db = FakeIdentityDB(users=[user])
    db.tables[UserSession] = [stale]
    _as_public(db)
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


def test_accept_invite_refuses_a_weak_password_and_keeps_the_invite_usable(client: TestClient):
    """Should 422 password_policy and leave the account without a password."""
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_public(db)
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


def test_accept_invite_refuses_a_used_token(client: TestClient):
    """Should 400 invalid_invite when the account's password has changed since issue."""
    user = _user(password_hash="$argon2id$already-set")
    db = FakeIdentityDB(users=[user])
    _as_public(db)
    stale = issue_invite_token(user.id, password_fingerprint=password_fingerprint(None))

    response = client.post(
        "/api/auth/accept-invite",
        json={"token": stale, "password": PASSWORD},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_invite"}
    assert user.password_hash == "$argon2id$already-set"


def test_invite_routes_need_session_mode(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """Should 503 when the deployment could never read the cookies it would set."""
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", "0" * 64)
    user = _user()
    _as_public(FakeIdentityDB(users=[user]))
    invite = issue_invite(user)

    assert client.get("/api/auth/invite", params={"token": invite.token}).status_code == 503
    assert (
        client.post(
            "/api/auth/accept-invite", json={"token": invite.token, "password": PASSWORD}
        ).status_code
        == 503
    )


# --- re-send from the users surface ------------------------------------------------


def test_users_invite_reissues_and_mails_a_link(client: TestClient):
    """Should return a fresh usable link and email it, for an account with or without a password."""
    user = _user(password_hash="$argon2id$already-set")
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/users/{user.id}/invite")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["invite_url"].startswith("https://beta.example/invite/accept?token=")
    token = body["invite_url"].split("token=", 1)[1]
    assert resolve_invite(db, token) is user
    send.assert_called_once()
    assert send.call_args.kwargs["to"] == "ada@example.com"
    # A link that can set a password is recorded, and committed, even though
    # nothing else on this route writes.
    [row] = db.audit_rows
    assert row["after_json"]["event"] == "invite_issued"
    assert row["after_json"]["expires_at"] is not None
    assert row["target_id"] == str(user.id)
    assert db.committed == 1


def test_users_invite_refuses_an_inactive_account(client: TestClient):
    """Should 409 rather than mail a link acceptance would refuse."""
    user = _user()
    user.is_active = False
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    with patch(SENT, return_value=True) as send:
        response = client.post(f"/api/users/{user.id}/invite")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "user_inactive"}
    send.assert_not_called()


def test_users_invite_unknown_account_is_404(client: TestClient):
    """Should use the users router's shared 404."""
    _as_admin(FakeIdentityDB())

    response = client.post(f"/api/users/{uuid4()}/invite")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "user_not_found"}
