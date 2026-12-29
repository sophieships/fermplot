"""The sign-up request flow: the public form, the admin review list, and invite links."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.tokens import issue_access_token, issue_invite_token
from app.db.database import SessionLocal
from app.models.domain import AccessRequest, User, Workspace, WorkspaceMembership
from app.services.access_requests import (
    AccessRequestNotPendingError,
    InvalidInviteError,
    approve_access_request,
    issue_invite,
    resolve_invite,
)
from tests.factories.access_requests import (
    APPROVE,
    DECLINE,
    commit_access_request,
    commit_workspace,
    decision_state,
)
from tests.factories.access_requests import admin as admin
from tests.factories.access_requests import admin_client as admin_client
from tests.factories.access_requests import mail as mail
from tests.factories.users import commit_user

pytestmark = pytest.mark.usefixtures("jwt_session_mode")

LIST = "/api/access-requests"
PASSWORD = "a-perfectly-good-password"
NO_PASSWORD_FINGERPRINT = "e3b0c44298fc1c14"


def _dated_request(created_at: datetime, **options) -> UUID:
    request_id = commit_access_request(**options)
    with SessionLocal() as db:
        db.get_one(AccessRequest, request_id).created_at = created_at
        db.commit()
    return request_id


def _invite(user_id: UUID) -> str:
    with SessionLocal() as db:
        return issue_invite(db.get_one(User, user_id)).token


def _resolve(token: str) -> UUID:
    with SessionLocal() as db:
        return resolve_invite(db, token).id


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "display_name": "Ada"},
        {"email": "ada@example.com", "display_name": "   "},
        {"email": "ada@example.com", "display_name": "Ada", "extra": "field"},
        {"email": "ada@example.com"},
    ],
)
def test_request_access_refuses_a_malformed_body(api_client, mail, payload: dict):
    response = api_client().post("/api/auth/request-access", json=payload)

    assert response.status_code == 422
    mail.assert_not_called()


@pytest.mark.integration
def test_request_access_stores_blank_optional_fields_as_null(requires_postgres, api_client, mail):
    response = api_client().post(
        "/api/auth/request-access",
        json={
            "email": "ada@example.com",
            "display_name": "Ada",
            "organization": "  ",
            "reason": "",
        },
    )

    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        row = db.scalars(select(AccessRequest)).one()
        assert (row.email, row.organization, row.reason) == ("ada@example.com", None, None)


@pytest.mark.core
@pytest.mark.integration
def test_review_routes_require_a_platform_admin(requires_postgres, api_client, principal_factory):
    request_id = commit_access_request()
    before = decision_state(request_id)
    client = api_client(principal=principal_factory(principal_type="user", platform_roles=[]))

    responses = [
        client.get(LIST),
        client.post(APPROVE.format(request_id), json={}),
        client.post(DECLINE.format(request_id)),
    ]

    for response in responses:
        assert response.status_code == 403, response.text
        assert response.json()["detail"] == {"code": "platform_admin_required"}
        assert "ada@example.com" not in response.text
    assert decision_state(request_id) == before


@pytest.mark.integration
def test_list_defaults_to_pending_newest_first(admin_client):
    _dated_request(datetime(2026, 8, 1, tzinfo=UTC), email="old@example.com")
    commit_access_request(email="no@example.com", status="declined")
    _dated_request(datetime(2026, 8, 2, tzinfo=UTC), email="new@example.com")

    response = admin_client.get(LIST)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert [entry["email"] for entry in body["requests"]] == ["new@example.com", "old@example.com"]
    entry = body["requests"][0]
    assert (entry["status"], entry["organization"]) == ("pending", "Analytical Engines")
    assert (entry["decided_at"], entry["user_id"]) == (None, None)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("status_filter", "expected"),
    [
        ("declined", ["no@example.com"]),
        ("all", ["no@example.com", "ada@example.com"]),
    ],
)
def test_list_honours_the_status_filter(admin_client, status_filter: str, expected: list):
    _dated_request(datetime(2026, 8, 1, tzinfo=UTC))
    _dated_request(datetime(2026, 8, 2, tzinfo=UTC), email="no@example.com", status="declined")

    response = admin_client.get(LIST, params={"status": status_filter})

    assert response.status_code == 200, response.text
    assert [entry["email"] for entry in response.json()["requests"]] == expected


def test_list_refuses_an_unknown_status(api_client, principal_factory):
    actor = principal_factory(principal_type="user", platform_roles=["admin"])

    response = api_client(principal=actor).get(LIST, params={"status": "bogus"})

    assert response.status_code == 422


@pytest.mark.integration
@pytest.mark.parametrize(
    ("display_name", "organization", "taken", "name", "slug"),
    [
        pytest.param(
            "Ada Lovelace",
            None,
            [],
            "Ada Lovelace's Lab",
            "ada-lovelace-s-lab",
            id="named-after-the-person",
        ),
        pytest.param(
            "Ada Lovelace",
            "Analytical Engines",
            ["analytical-engines", "analytical-engines-2"],
            "Analytical Engines",
            "analytical-engines-3",
            id="taken-slug",
        ),
        pytest.param(
            "A" * 255, None, [], "A" * 249 + "'s Lab", "a" * 80, id="name-truncated-to-the-column"
        ),
    ],
)
def test_approval_names_the_workspace(
    admin_client, mail, display_name, organization, taken, name, slug
):
    for existing in taken:
        commit_workspace(existing, existing.title())
    request_id = commit_access_request(organization=organization)
    with SessionLocal() as db:
        db.get_one(AccessRequest, request_id).display_name = display_name
        db.commit()

    response = admin_client.post(APPROVE.format(request_id), json={"grant_demo_workspace": True})

    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        owned = db.scalars(
            select(Workspace)
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
            .join(User, User.id == WorkspaceMembership.user_id)
            .where(User.email == "ada@example.com")
        ).one()
        assert (owned.name, owned.slug) == (name, slug)


@pytest.mark.core
@pytest.mark.integration
def test_concurrent_decisions_cannot_both_win(admin, admin_client):
    request_id = commit_access_request()
    with SessionLocal() as stale:
        seen = stale.get_one(AccessRequest, request_id)
        assert seen.status == "pending"
        assert admin_client.post(DECLINE.format(request_id)).status_code == 200
        accounts = stale.scalar(select(func.count()).select_from(User))

        with pytest.raises(AccessRequestNotPendingError, match="concurrently"):
            approve_access_request(
                stale,
                seen,
                decided_by=admin.id,
                platform_admin=False,
                grant_demo_workspace=False,
                workspace_name=None,
            )
        assert stale.scalar(select(func.count()).select_from(User)) == accounts
        stale.rollback()
    with SessionLocal() as db:
        assert db.get_one(AccessRequest, request_id).status == "declined"


@pytest.mark.integration
def test_invite_round_trip_resolves_the_account(requires_postgres):
    user_id = commit_user()
    with SessionLocal() as db:
        invite = issue_invite(db.get_one(User, user_id))

    assert _resolve(invite.token) == user_id
    assert invite.expires_at - datetime.now(UTC) > timedelta(days=6)


@pytest.mark.core
@pytest.mark.integration
@pytest.mark.parametrize("state", ["unknown", "inactive", "expired", "access-token"])
def test_an_unusable_invite_is_refused_without_naming_the_account(
    requires_postgres, api_client, state
):
    user_id = commit_user()
    token = _invite(user_id)
    if state == "unknown":
        token = issue_invite_token(
            uuid4(), password_fingerprint=NO_PASSWORD_FINGERPRINT, link_generation=0
        )
    elif state == "inactive":
        with SessionLocal() as db:
            db.get_one(User, user_id).is_active = False
            db.commit()
    elif state == "expired":
        token = issue_invite_token(
            user_id,
            password_fingerprint=NO_PASSWORD_FINGERPRINT,
            link_generation=0,
            ttl=timedelta(seconds=-1),
        )
    else:
        token = issue_access_token(user_id)

    with pytest.raises(InvalidInviteError):
        _resolve(token)
    response = api_client().get("/api/auth/invite", params={"token": token})

    assert response.status_code == 400
    assert response.json() == {"detail": {"code": "invalid_invite"}}


@pytest.mark.integration
def test_get_invite_previews_the_account(requires_postgres, api_client):
    token = _invite(commit_user())

    response = api_client().get("/api/auth/invite", params={"token": token})

    assert response.status_code == 200, response.text
    assert response.json() == {"email": "ada@example.com", "display_name": "Ada Lovelace"}


def test_invite_routes_need_session_mode(api_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    client = api_client()
    token = issue_invite_token(
        uuid4(), password_fingerprint=NO_PASSWORD_FINGERPRINT, link_generation=0
    )

    responses = [
        client.get("/api/auth/invite", params={"token": token}),
        client.post("/api/auth/accept-invite", json={"token": token, "password": PASSWORD}),
    ]

    assert [response.status_code for response in responses] == [503, 503]
