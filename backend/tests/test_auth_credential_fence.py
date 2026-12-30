"""Public credential writes re-check their authority, bound their waits and commit once."""

from __future__ import annotations

from threading import Thread
from time import sleep
from uuid import UUID

import pytest
from sqlalchemy import text, update

from app.core.tokens import INVITE_TTL_ENV, PASSWORD_RESET_TTL_ENV, REFRESH_TTL_ENV
from app.db.database import SessionLocal
from app.models.domain import SessionRevocationReason, User
from app.services.sessions import revoke_all_sessions_for_user
from app.services.users import assign_membership, lock_existing_user
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.factories.access_requests import commit_workspace
from tests.factories.credentials import (
    AUTH_BUSY,
    DEMO,
    INVALID_CREDENTIALS,
    INVALID_REFRESH,
    LOGOUT,
    RECOVERY,
    account,
    after_first_lock,
    assert_session_cookies,
    audit_events,
    before_first_lock,
    coded,
    cookie_headers,
    credential_state,
    families,
    held,
    held_until_released,
    live_families,
    lock_family_row,
    lock_user_row,
    no_new_session,
    prepared_request,
    refresh_with,
    release_once_waited,
    sign_in,
)
from tests.factories.credentials import (
    credential_client as credential_client,
)
from tests.factories.credentials import (
    demo_account as demo_account,
)
from tests.factories.users import login_mode as login_mode
from tests.platform_route_support import wait_for_a_lock_waiter

pytestmark = [pytest.mark.integration, pytest.mark.core]

REFUSED = {
    "login": INVALID_CREDENTIALS,
    "refresh": INVALID_REFRESH,
    **{kind: (400, recovery.refusal) for kind, recovery in RECOVERY.items()},
}


def _set_active(user_id, active: bool) -> None:
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == user_id).values(is_active=active))
        if not active:
            revoke_all_sessions_for_user(db, user_id, reason=SessionRevocationReason.DEACTIVATED)
        db.commit()


def _assert_busy(response) -> None:
    assert coded(response) == AUTH_BUSY
    assert response.headers["Retry-After"] == "1"
    assert cookie_headers(response) == {}


def test_credential_write_is_refused_when_the_account_is_deactivated_before_commit(
    credential_client,
):
    user_id = account()
    for route in ("login", "refresh", *RECOVERY):
        _set_active(user_id, True)
        send = prepared_request(credential_client, route, user_id)
        before = credential_state()

        with before_first_lock(lambda: _set_active(user_id, False)):
            response = send()

        assert coded(response) == REFUSED[route]
        assert set(cookie_headers(response)) <= {"fermplot_access", "fermplot_refresh"}
        assert no_new_session(response), route
        assert credential_state().current_tokens == before.current_tokens, route
        assert live_families(user_id) == [], route
        assert audit_events(user_id) == [], route


def test_credential_write_answers_busy_and_commits_nothing_while_the_account_is_locked(
    credential_client, demo_account, monkeypatch
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "200")
    user_id = account()
    for route in ("login", "demo", *RECOVERY):
        send = prepared_request(credential_client, route, user_id)
        before = credential_state()

        with held(lambda db: lock_user_row(db, demo_account if route == "demo" else user_id)):  # noqa: B023
            response = send()

        _assert_busy(response)
        assert credential_state() == before, route


def test_refresh_answers_busy_and_logout_still_signs_out_while_the_family_is_locked(
    credential_client, monkeypatch
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "200")
    user_id = account()
    token = assert_session_cookies(sign_in(credential_client))
    before = credential_state()
    [family] = families(user_id)

    with held(lambda db: lock_family_row(db, family.id)):
        refreshed = refresh_with(credential_client, token)
        logged_out = credential_client.post(LOGOUT)

    _assert_busy(refreshed)
    assert logged_out.status_code == 204
    assert credential_state() == before
    assert [family.id for family in live_families(user_id)] == [family.id]


def test_login_answers_busy_when_a_principal_lookup_times_out(credential_client, monkeypatch):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "200")
    user_id = account()

    for table in ("user_roles", "workspace_memberships"):
        lock = text(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
        with held(lambda db: db.execute(lock)):  # noqa: B023
            response = sign_in(credential_client)

        _assert_busy(response)
        assert families(user_id) == [], table


def test_delegated_principal_lookup_timeout_answers_delegated_authority_busy(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    with held(lambda db: db.execute(text("LOCK TABLE user_roles IN ACCESS EXCLUSIVE MODE"))):
        response = client.get("/api/runs", headers=_bearer(secret))

    assert coded(response) == (503, "delegated_authority_busy")
    assert response.headers["Retry-After"] == "1"


@pytest.mark.parametrize(
    ("route", "ttl"),
    [
        ("invite", INVITE_TTL_ENV),
        ("password_reset", PASSWORD_RESET_TTL_ENV),
        ("refresh", REFRESH_TTL_ENV),
    ],
)
def test_credential_expiring_during_lock_wait_writes_nothing(
    credential_client, monkeypatch, route, ttl
):
    monkeypatch.setenv(ttl, "2")
    user_id = account()
    send = prepared_request(credential_client, route, user_id)
    before = credential_state()

    with held_until_released(lambda db: lock_user_row(db, user_id)) as release:
        watcher = release_once_waited(release, after=lambda: sleep(2.5))
        response = send()
        watcher.join(10)

    assert coded(response) == REFUSED[route]
    assert no_new_session(response)
    assert credential_state() == before


def _grant_another_workspace(user_id: UUID, workspace_id: UUID) -> None:
    with SessionLocal() as db:
        user = lock_existing_user(db, user_id)
        assign_membership(db, user, workspace_id=workspace_id, role_name="viewer")
        db.commit()


@pytest.mark.parametrize("route", ["demo", "refresh"])
def test_demo_safety_change_cannot_publish_an_unsafe_session(
    credential_client, demo_account, route
):
    other = commit_workspace("other-lab", "Other Lab")
    if route == "refresh":
        token = assert_session_cookies(credential_client.post(DEMO))
        send = lambda: refresh_with(credential_client, token)  # noqa: E731
    else:
        send = lambda: credential_client.post(DEMO)  # noqa: E731
    writer = Thread(target=_grant_another_workspace, args=(demo_account, other))

    def race() -> None:
        writer.start()
        wait_for_a_lock_waiter()

    with after_first_lock(race):
        response = send()
    writer.join(10)

    published = assert_session_cookies(response)
    assert coded(refresh_with(credential_client, published)) == INVALID_REFRESH
    assert live_families(demo_account) == []
