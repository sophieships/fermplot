"""Public credential writes re-check their authority, bound their waits and commit once."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import text, update

from app.core.clock import utc_now
from app.db.database import SessionLocal
from app.models.domain import User, UserSession
from tests.delegated_fixtures import _bearer, _mint, delegated as delegated
from tests.factories.credentials import (
    INVALID_CREDENTIALS,
    INVALID_REFRESH,
    LOGIN,
    PASSWORD,
    RECOVERY,
    account,
    assert_session_cookies,
    audit_events,
    before_first_lock,
    coded,
    cookie_headers,
    credential_client as credential_client,
    families,
    held,
    recovery_token,
    redeem,
    refresh_with,
    stored_hash,
)
from tests.factories.users import login_mode as login_mode

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _deactivate(user_id) -> None:
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == user_id).values(is_active=False))
        db.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=utc_now(), revoked_reason="deactivated")
        )
        db.commit()


def _login(client):
    return client.post(LOGIN, json={"email": "ada@example.com", "password": PASSWORD})


def _prepared(client, route: str, user_id) -> tuple[Callable[[], object], tuple[int, str]]:
    """Return a ready request for ``route`` and the refusal its credential would answer."""
    if route == "login":
        return (lambda: _login(client)), INVALID_CREDENTIALS
    if route == "refresh":
        token = assert_session_cookies(_login(client))
        return (lambda: refresh_with(client, token)), INVALID_REFRESH
    token = recovery_token(route, user_id)
    return (lambda: redeem(client, route, token)), (400, RECOVERY[route].refusal)


EACH_FENCED_ROUTE = pytest.mark.parametrize("route", ["login", "refresh", "invite", "password_reset"])


@EACH_FENCED_ROUTE
def test_credential_write_is_refused_when_the_account_is_deactivated_before_commit(
    credential_client, route
):
    user_id = account()
    send, expected = _prepared(credential_client, route, user_id)
    password_hash = stored_hash(user_id)
    family_tokens = {family.id: family.current_token_id for family in families(user_id)}

    with before_first_lock(lambda: _deactivate(user_id)):
        response = send()

    assert coded(response) == expected
    assert set(cookie_headers(response)) <= {"fermplot_access", "fermplot_refresh"}
    assert all(header.split(";")[0].endswith('=""') for header in cookie_headers(response).values())
    assert stored_hash(user_id) == password_hash
    assert {family.id: family.current_token_id for family in families(user_id)} == family_tokens
    assert all(family.revoked_at is not None for family in families(user_id))
    assert audit_events(user_id) == []


def test_delegated_principal_lookup_timeout_answers_delegated_authority_busy(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    with held(lambda db: db.execute(text("LOCK TABLE user_roles IN ACCESS EXCLUSIVE MODE"))):
        response = client.get("/api/runs", headers=_bearer(secret))

    assert coded(response) == (503, "delegated_authority_busy")
    assert response.headers["Retry-After"] == "1"
