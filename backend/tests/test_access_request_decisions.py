"""Approving and declining sign-up requests, observed through the API and the database."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.api.endpoints import access_requests as access_requests_endpoint
from app.core.demo_access import DEMO_WORKSPACE_SLUG
from app.db.database import SessionLocal
from app.models.domain import AccessRequest, AuditLog, Role, User, Workspace, WorkspaceMembership
from app.schemas.auth import Principal
from tests.factories.access_requests import (
    APPROVE,
    DECLINE,
    commit_access_request,
    commit_workspace,
    decision_state,
)
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    mail as mail,
)
from tests.factories.credentials import RECOVERY, REPLACEMENT, recovery_token
from tests.platform_route_support import before_call, refusal, wait_for_a_lock_waiter

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]

INVITE_PREFIX = "https://beta.example/invite/accept?token="


@pytest.fixture
def failing_client(api_client, admin):
    return api_client(principal=admin, raise_server_exceptions=False)


def _account(email: str = "ada@example.com") -> User:
    with SessionLocal() as db:
        return db.scalars(select(User).where(User.email == email)).one()


def _memberships(response) -> dict[str, str]:
    return {m["workspace_slug"]: m["role"] for m in response.json()["user"]["memberships"]}


def test_approve_creates_the_account_its_workspace_and_an_invite(admin, admin_client, mail):
    commit_workspace(DEMO_WORKSPACE_SLUG, "Demo Lab")
    request_id = commit_access_request()

    response = admin_client.post(APPROVE.format(request_id), json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["request"]["status"] == "approved"
    assert body["user"]["email"] == "ada@example.com"
    assert body["user"]["platform_roles"] == []
    assert _memberships(response) == {"analytical-engines": "admin", DEMO_WORKSPACE_SLUG: "viewer"}
    assert body["invite_url"].startswith(INVITE_PREFIX)
    assert "password_hash" not in response.text
    user = _account()
    assert user.password_hash is None and user.is_active
    with SessionLocal() as db:
        decided = db.get_one(AccessRequest, request_id)
        assert (decided.decided_by_user_id, decided.user_id) == (admin.id, user.id)
        assert decided.decided_at is not None
        workspace = db.scalars(
            select(Workspace).where(Workspace.slug == "analytical-engines")
        ).one()
        assert workspace.name == "Analytical Engines"
        assert (
            len(
                db.scalars(
                    select(WorkspaceMembership).where(
                        WorkspaceMembership.user_id == user.id, WorkspaceMembership.is_active
                    )
                ).all()
            )
            == 2
        )
        created, review, invited = db.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    assert {row.workspace_id for row in (created, review, invited)} == {None}
    assert (created.action, created.target_type, created.target_id) == (
        "create",
        "user",
        str(user.id),
    )
    assert created.after_json["via"] == "access_request_approval"
    assert created.after_json["password_set"] is False
    assert (review.action, review.target_type, review.target_id) == (
        "review",
        "access_request",
        str(request_id),
    )
    assert review.after_json["status"] == "approved"
    assert review.after_json["workspace_slug"] == "analytical-engines"
    assert review.after_json["demo_workspace"] is True
    assert (invited.target_id, invited.after_json["event"]) == (str(user.id), "invite_issued")
    mail.assert_called_once()
    assert mail.call_args.kwargs["to"] == "ada@example.com"
    assert body["invite_url"] in mail.call_args.kwargs["text"]


def test_approve_options_grant_platform_admin_and_skip_the_demo(admin_client, mail):
    commit_workspace(DEMO_WORKSPACE_SLUG, "Demo Lab")
    request_id = commit_access_request()

    response = admin_client.post(
        APPROVE.format(request_id),
        json={
            "platform_admin": True,
            "grant_demo_workspace": False,
            "workspace_name": "Babbage Works",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["user"]["platform_roles"] == ["admin"]
    assert _memberships(response) == {"babbage-works": "admin"}
    with SessionLocal() as db:
        assert db.scalar(select(Workspace.name).where(Workspace.slug == "babbage-works")) == (
            "Babbage Works"
        )


def test_access_decision_and_password_reset_audits_omit_request_metadata(admin_client, mail):
    request_id = commit_access_request()
    headers = {"X-Real-IP": "192.0.2.15", "User-Agent": "Account audit browser"}
    approved = admin_client.post(
        APPROVE.format(request_id), json={"grant_demo_workspace": False}, headers=headers
    )
    assert approved.status_code == 200, approved.text

    user_id = _account().id
    reset = admin_client.post(
        RECOVERY["password_reset"].path,
        json={"token": recovery_token("password_reset", user_id), "password": REPLACEMENT},
        headers=headers,
    )
    assert reset.status_code == 200, reset.text

    with SessionLocal() as db:
        decision = db.scalars(select(AuditLog).where(AuditLog.target_id == str(request_id))).one()
        password_reset = db.scalars(
            select(AuditLog).where(
                AuditLog.target_id == str(user_id),
                AuditLog.after_json["event"].astext == "password_reset",
            )
        ).one()
        for row in (decision, password_reset):
            assert (row.workspace_id, row.ip_address, row.user_agent) == (None, None, None)


def test_approve_admits_a_viewer_to_the_configured_example_workspace(
    api_client, admin_client, mail, monkeypatch
):
    monkeypatch.setenv("DEMO_WORKSPACE_SLUG", "alpha-studies")
    example = commit_workspace("alpha-studies", "Alpha studies")
    commit_workspace(DEMO_WORKSPACE_SLUG, "Demo Lab")
    request_id = commit_access_request()

    approved = admin_client.post(APPROVE.format(request_id), json={})

    assert approved.status_code == 200, approved.text
    assert _memberships(approved) == {"analytical-engines": "admin", "alpha-studies": "viewer"}
    user = _account()
    member = api_client(
        principal=Principal(
            id=user.id, display_name=user.display_name, principal_type="user", roles=[]
        )
    )
    upload = member.post(
        "/api/upload",
        headers={"X-Workspace-ID": str(example)},
        files={"file": ("run.csv", b"time,value\n0,1\n", "text/csv")},
    )
    assert refusal(upload) == (403, "workspace_permission_denied")


def test_approve_refuses_a_request_already_decided(admin_client, mail):
    request_id = commit_access_request(status="approved")
    before = decision_state(request_id)

    response = admin_client.post(APPROVE.format(request_id))

    assert refusal(response) == (409, "access_request_not_pending")
    assert decision_state(request_id) == before
    mail.assert_not_called()


def test_approve_refuses_when_the_address_gained_an_account(admin_client, mail):
    request_id = commit_access_request()
    with SessionLocal() as db:
        db.add(User(id=uuid4(), email="ada@example.com", display_name="Ada"))
        db.commit()
    before = decision_state(request_id)

    response = admin_client.post(APPROVE.format(request_id))

    assert refusal(response) == (409, "email_already_exists")
    assert decision_state(request_id) == before
    assert before.request[0] == "pending"


def test_approve_mints_the_invite_before_committing(failing_client, mail, monkeypatch):
    request_id = commit_access_request()
    before = decision_state(request_id)

    def refuse(*_args, **_kwargs):
        raise RuntimeError("JWT_SECRET must be set")

    monkeypatch.setattr("app.services.access_requests.issue_invite_token", refuse)
    response = failing_client.post(APPROVE.format(request_id))

    assert response.status_code == 500
    assert decision_state(request_id) == before
    mail.assert_not_called()


def test_approve_failing_after_audit_staging_commits_nothing(failing_client, mail, monkeypatch):
    monkeypatch.setenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", "bogus")
    request_id = commit_access_request()
    before = decision_state(request_id)

    response = failing_client.post(APPROVE.format(request_id))

    assert response.status_code == 500
    assert decision_state(request_id) == before
    mail.assert_not_called()


def test_approve_audit_integrity_failure_returns_500_and_rolls_back(
    failing_client, mail, monkeypatch
):
    request_id = commit_access_request()
    before = decision_state(request_id)

    def collide():
        raise IntegrityError("INSERT INTO audit_logs", {}, Exception("duplicate key"))

    before_call(monkeypatch, access_requests_endpoint, "record_invite_issued", collide)
    response = failing_client.post(APPROVE.format(request_id))

    assert response.status_code == 500
    assert decision_state(request_id) == before
    mail.assert_not_called()


def test_approve_with_a_missing_role_row_leaves_the_request_pending(admin_client, mail):
    request_id = commit_access_request()
    with SessionLocal() as db:
        db.execute(delete(Role).where(Role.name == "viewer"))
        db.commit()
    before = decision_state(request_id)

    response = admin_client.post(APPROVE.format(request_id))

    assert refusal(response) == (422, "unknown_role")
    assert decision_state(request_id) == before
    assert before.request[0] == "pending"


def test_approve_losing_a_concurrent_account_create_is_a_conflict(admin_client, mail):
    request_id = commit_access_request()

    with SessionLocal() as blocker, ThreadPoolExecutor(max_workers=1) as pool:
        blocker.add(User(id=uuid4(), email="ada@example.com", display_name="Blocker"))
        blocker.flush()
        pending = pool.submit(admin_client.post, APPROVE.format(request_id))
        wait_for_a_lock_waiter()
        blocker.commit()
        response = pending.result(timeout=10)

    assert refusal(response) == (409, "access_request_conflict")
    assert decision_state(request_id).request[0] == "pending"
    assert _account().display_name == "Blocker"
    with SessionLocal() as db:
        assert db.scalar(select(Workspace).where(Workspace.slug == "analytical-engines")) is None
    mail.assert_not_called()


def test_approve_unknown_request_is_404(admin_client):
    response = admin_client.post(APPROVE.format(uuid4()))

    assert refusal(response) == (404, "access_request_not_found")


def test_decline_marks_the_request_and_tells_no_one(admin, admin_client, mail):
    request_id = commit_access_request()
    before = decision_state(request_id)

    response = admin_client.post(DECLINE.format(request_id))

    assert response.status_code == 200, response.text
    assert response.json()["request"]["status"] == "declined"
    after = decision_state(request_id)
    assert after.request == ("declined", admin.id, None)
    assert (after.users, after.workspaces, after.audit_rows) == (
        before.users,
        before.workspaces,
        before.audit_rows + 1,
    )
    with SessionLocal() as db:
        row = db.scalars(select(AuditLog)).one()
    assert (row.action, row.target_type, row.target_id) == (
        "review",
        "access_request",
        str(request_id),
    )
    assert row.before_json == {"status": "pending"}
    assert row.after_json["status"] == "declined"
    assert row.after_json["email"] == "ada@example.com"
    mail.assert_not_called()


def test_decline_refuses_a_request_already_decided(admin_client):
    request_id = commit_access_request(status="declined")
    before = decision_state(request_id)

    response = admin_client.post(DECLINE.format(request_id))

    assert refusal(response) == (409, "access_request_not_pending")
    assert decision_state(request_id) == before


@pytest.mark.parametrize(
    "first, second, code",
    [
        (APPROVE, APPROVE, "email_already_exists"),
        (DECLINE, APPROVE, "access_request_not_pending"),
        (DECLINE, DECLINE, "access_request_not_pending"),
    ],
    ids=["approve-approve", "decline-approve", "decline-decline"],
)
def test_a_repeated_decision_is_refused_and_writes_nothing(admin_client, mail, first, second, code):
    request_id = commit_access_request()
    assert admin_client.post(first.format(request_id)).status_code == 200
    decided = decision_state(request_id)

    response = admin_client.post(second.format(request_id))

    assert refusal(response) == (409, code)
    assert decision_state(request_id) == decided


def test_the_development_persona_can_approve_with_auth_disabled(
    api_client, admin, mail, monkeypatch
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    persona = admin.model_copy(
        update={"credential_type": None, "session_id": None, "credential_expires_at": None}
    )
    request_id = commit_access_request()

    response = api_client(principal=persona).post(APPROVE.format(request_id))

    assert response.status_code == 200, response.text
    assert decision_state(request_id).request[0] == "approved"
