"""A session's access token reads only while its refresh-token family is live."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text

from app.core.auth import JWT_ACCESS_COOKIE, require_auth
from app.core.tokens import issue_access_token, refresh_ttl
from app.db.database import SessionLocal
from app.kernel.wire import WORKSPACE_ID_HEADER
from tests.factories.access_requests import commit_workspace
from tests.factories.credentials import (
    INVALID_REFRESH,
    LOGOUT,
    account,
    assert_session_cookies,
    coded,
    families,
    recovery_token,
    redeem,
    refresh_with,
    sign_in,
)
from tests.factories.credentials import (
    credential_client as credential_client,
)
from tests.factories.users import (
    commit_membership,
    commit_session,
    outlive_family,
)
from tests.factories.users import (
    login_mode as login_mode,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]

RUNS = "/api/runs"
EXPIRED_ACCESS = (401, "Invalid session token")
PAST_LIFETIME = timedelta(minutes=1)
INSIDE_LIFETIME = -timedelta(minutes=1)


def _scientist() -> tuple[UUID, UUID]:
    user_id = account(platform_roles=("scientist",))
    workspace_id = commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace_id, "scientist")
    return user_id, workspace_id


def _read_runs(client, access_token: str, workspace_id: UUID):
    client.cookies.clear()
    client.cookies.set(JWT_ACCESS_COOKIE, access_token)
    return client.get(RUNS, headers={WORKSPACE_ID_HEADER: str(workspace_id)})


def _refused(response) -> tuple[int, str]:
    assert response.headers["WWW-Authenticate"] == "Bearer"
    return response.status_code, response.json()["detail"]


def _signed_in(client) -> tuple[str, str]:
    response = sign_in(client)
    refresh = assert_session_cookies(response)
    return response.cookies[JWT_ACCESS_COOKIE], refresh


def _age_family(family_id: UUID, by: timedelta) -> None:
    with SessionLocal() as db:
        db.execute(
            text(
                "UPDATE user_sessions SET created_at = now() - :by, last_rotated_at = now() - :by"
                " WHERE id = :id"
            ),
            {"by": by, "id": family_id},
        )
        db.commit()


def test_a_live_session_reads(credential_client):
    _, workspace_id = _scientist()
    access, _ = _signed_in(credential_client)

    assert _read_runs(credential_client, access, workspace_id).status_code == 200


def test_a_signed_out_session_stops_reading(credential_client):
    _, workspace_id = _scientist()
    access, _ = _signed_in(credential_client)
    assert credential_client.post(LOGOUT).status_code == 204

    assert _refused(_read_runs(credential_client, access, workspace_id)) == EXPIRED_ACCESS


def test_reuse_detection_stops_the_family_reading(credential_client):
    user_id, workspace_id = _scientist()
    access, original = _signed_in(credential_client)
    first = assert_session_cookies(refresh_with(credential_client, original))
    assert refresh_with(credential_client, first).status_code == 200
    assert coded(refresh_with(credential_client, original)) == INVALID_REFRESH
    assert [family.revoked_reason for family in families(user_id)] == ["reuse_detected"]

    assert _refused(_read_runs(credential_client, access, workspace_id)) == EXPIRED_ACCESS


def test_a_password_reset_stops_older_sessions_reading(credential_client):
    user_id, workspace_id = _scientist()
    access, _ = _signed_in(credential_client)

    token = recovery_token("password_reset", user_id)
    assert redeem(credential_client, "password_reset", token).status_code == 200

    assert _refused(_read_runs(credential_client, access, workspace_id)) == EXPIRED_ACCESS


def test_a_family_past_its_refresh_window_stops_reading_and_refreshing(credential_client):
    user_id, workspace_id = _scientist()
    access, refresh = _signed_in(credential_client)
    [family] = families(user_id)
    _age_family(family.id, refresh_ttl() + timedelta(hours=1))

    assert _refused(_read_runs(credential_client, access, workspace_id)) == EXPIRED_ACCESS
    assert coded(refresh_with(credential_client, refresh)) == INVALID_REFRESH
    assert [family.revoked_at for family in families(user_id)] == [None]


def _signed_in_since(client, user_id: UUID, beyond: timedelta) -> tuple[str, str]:
    access, refresh = _signed_in(client)
    [family] = families(user_id)
    with SessionLocal() as db:
        outlive_family(db, family.id, beyond=beyond)
        db.commit()
    return access, refresh


def test_a_family_past_its_lifetime_cannot_refresh(credential_client):
    user_id, _ = _scientist()
    _, refresh = _signed_in_since(credential_client, user_id, PAST_LIFETIME)

    assert coded(refresh_with(credential_client, refresh)) == INVALID_REFRESH
    assert [family.revoked_at for family in families(user_id)] == [None]


def test_a_family_past_its_lifetime_cannot_read(credential_client):
    user_id, workspace_id = _scientist()
    access, _ = _signed_in_since(credential_client, user_id, PAST_LIFETIME)

    assert _refused(_read_runs(credential_client, access, workspace_id)) == EXPIRED_ACCESS


def test_a_family_just_inside_its_lifetime_reads_and_refreshes(credential_client):
    user_id, workspace_id = _scientist()
    access, refresh = _signed_in_since(credential_client, user_id, INSIDE_LIFETIME)

    assert _read_runs(credential_client, access, workspace_id).status_code == 200
    assert refresh_with(credential_client, refresh).status_code == 200


@pytest.mark.parametrize("names", ["no_session", "unknown_session", "another_accounts_session"])
def test_an_access_token_without_its_own_live_family_is_refused(credential_client, names):
    user_id, workspace_id = _scientist()
    other = account("grace@example.com")
    session_id = {
        "no_session": None,
        "unknown_session": UUID(int=1),
        "another_accounts_session": commit_session(other),
    }[names]

    access = issue_access_token(user_id, session_id=session_id)

    assert _refused(_read_runs(credential_client, access, workspace_id)) == EXPIRED_ACCESS


@pytest.mark.parametrize("source", ["cookie", "bearer", "both"])
def test_require_auth_resolves_the_session_credential(credential_client, http_request, source):
    user_id = account(platform_roles=("scientist",))
    session_id = commit_session(user_id)
    token = issue_access_token(user_id, session_id=session_id)
    cookie = [(b"cookie", f"{JWT_ACCESS_COOKIE}={token}".encode())] if source != "bearer" else []
    bearer = issue_access_token(UUID(int=2)) if source == "both" else token

    with SessionLocal() as db:
        principal = require_auth(
            request=http_request(path="/api/auth/me", headers=cookie),
            x_api_key=None,
            authorization=None if source == "cookie" else f"Bearer {bearer}",
            db=db,
        )

    assert (principal.id, principal.principal_type, principal.email) == (
        user_id,
        "user",
        "ada@example.com",
    )
    assert (principal.roles, principal.registered) == (["scientist"], True)
    assert (principal.credential_type, principal.session_id) == ("session", session_id)
    assert principal.credential_expires_at > datetime.now(UTC)
    assert {"credential_expires_at", "session_id", "credential_type"}.isdisjoint(
        principal.model_dump()
    )
