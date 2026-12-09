"""Sign-in, sign-out and refresh answers on PostgreSQL: cookies, claims, origins and limits."""

from __future__ import annotations

import re
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.session_cookies import JWT_REFRESH_COOKIE
from app.core.auth import JWT_ACCESS_COOKIE
from app.core.rate_limit import LOGIN_LIMIT, limiter
from app.core.tokens import (
    TokenType,
    access_ttl,
    decode_token,
    issue_refresh_token,
    refresh_ttl,
)
from app.main import app
from tests.factories.access_requests import commit_workspace
from tests.factories.credentials import (
    INVALID_CREDENTIALS,
    INVALID_REFRESH,
    LOGIN,
    LOGOUT,
    PASSWORD,
    account,
    assert_session_cookies,
    coded,
    cookie_headers,
    families,
    refresh_with,
    sign_in,
)
from tests.factories.credentials import (
    credential_client as credential_client,
)
from tests.factories.users import commit_membership, commit_session
from tests.factories.users import login_mode as login_mode

pytestmark = pytest.mark.integration


def _attributes(response, name: str) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for part in cookie_headers(response)[name].split(";")[1:]:
        key, _, value = part.strip().partition("=")
        attributes[key.lower()] = value
    return attributes


def _scientist_in_a_lab():
    user_id = account(platform_roles=("scientist",))
    commit_membership(user_id, commit_workspace("lab", "Lab"), "scientist")
    return user_id


@pytest.mark.parametrize("environment,secure", [("production", True), ("development", False)])
def test_login_issues_a_scoped_session(credential_client, monkeypatch, environment, secure):
    monkeypatch.setenv("ENV", environment)
    user_id = _scientist_in_a_lab()

    response = credential_client.post(
        LOGIN,
        json={"email": "  Ada@Example.COM ", "password": PASSWORD},
        headers={"User-Agent": "suite/1.0", "X-Real-IP": "203.0.113.9"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["id"], body["principal_type"], body["roles"]) == (
        str(user_id),
        "user",
        ["scientist"],
    )
    assert "password_hash" not in body
    assert body["active_workspace"]["slug"] == "lab"
    for cookie in (JWT_ACCESS_COOKIE, JWT_REFRESH_COOKIE):
        attributes = _attributes(response, cookie)
        assert ("secure" in attributes) is secure
        assert attributes["max-age"] == str(int(refresh_ttl().total_seconds()))
    [session] = families(user_id)
    access = decode_token(response.cookies[JWT_ACCESS_COOKIE], TokenType.ACCESS)
    refresh = decode_token(response.cookies[JWT_REFRESH_COOKIE], TokenType.REFRESH)
    assert access.subject == refresh.subject == user_id
    assert access.session_id == refresh.session_id == session.id
    assert refresh.token_id == session.current_token_id
    assert access.expires_at - access.issued_at <= access_ttl()
    assert (session.user_agent, session.ip_address) == ("suite/1.0", "203.0.113.9")


def test_login_refuses_a_refresh_token_offered_as_the_password(credential_client):
    user_id = account()

    response = sign_in(credential_client, password=issue_refresh_token(user_id, session_id=uuid4()))

    assert coded(response) == INVALID_CREDENTIALS
    assert families(user_id) == []


@pytest.mark.parametrize(
    "headers_for_attempt",
    [
        pytest.param(lambda attempt: {"X-Forwarded-For": "203.0.113.77"}, id="one-client"),
        pytest.param(
            lambda attempt: {"X-Forwarded-For": f"198.51.100.{attempt}, 203.0.113.9"},
            id="rotating-x-forwarded-for",
        ),
        pytest.param(
            lambda attempt: {"X-Real-IP": "198.51.100.42", "X-Forwarded-For": f"10.0.0.{attempt}"},
            id="forged-x-real-ip",
        ),
    ],
)
def test_login_rate_limit_trips_before_the_general_auth_budget(
    credential_client, monkeypatch, headers_for_attempt
):
    """Only the last X-Forwarded-For entry is trustworthy; nginx appends the real peer there."""
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    account()
    limiter.reset()
    monkeypatch.setattr(limiter, "enabled", True)

    statuses = [
        credential_client.post(
            LOGIN,
            json={"email": "ada@example.com", "password": "wrong-password-guess"},
            headers=headers_for_attempt(attempt),
        ).status_code
        for attempt in range(burst + 1)
    ]

    assert statuses[:burst] == [401] * burst
    assert statuses[-1] == 429


def test_logout_clears_both_cookies(credential_client):
    account()
    assert_session_cookies(sign_in(credential_client))

    response = credential_client.post(LOGOUT)

    assert response.status_code == 204
    assert response.content == b""
    assert _attributes(response, JWT_ACCESS_COOKIE)["max-age"] == "0"
    assert _attributes(response, JWT_REFRESH_COOKIE)["max-age"] == "0"
    assert _attributes(response, JWT_REFRESH_COOKIE)["path"] == "/api/auth"
    assert JWT_ACCESS_COOKIE not in credential_client.cookies
    assert JWT_REFRESH_COOKIE not in credential_client.cookies


@pytest.mark.parametrize(
    ("configured", "headers"),
    [
        pytest.param(None, {"Origin": "http://testserver"}, id="own-origin"),
        pytest.param(None, {}, id="no-origin"),
        pytest.param(
            None,
            {
                "Origin": "https://app.example",
                "Host": "app.example",
                "X-Forwarded-Proto": "https, http",
            },
            id="browser-scheme-first",
        ),
        pytest.param("https://app.example", {"Origin": "https://app.example"}, id="exact"),
        pytest.param(
            "https://app.example/", {"Origin": "https://app.example"}, id="trailing-slash"
        ),
        pytest.param(
            "  https://app.example  ",
            {"Origin": "https://app.example"},
            id="surrounding-whitespace",
        ),
    ],
)
def test_login_accepts_a_trusted_origin(credential_client, monkeypatch, configured, headers):
    if configured is not None:
        monkeypatch.setenv("ALLOWED_ORIGINS", configured)
        headers = {**headers, "Host": "other.example"}
    account()

    response = credential_client.post(
        LOGIN, json={"email": "ada@example.com", "password": PASSWORD}, headers=headers
    )

    assert response.status_code == 200, response.text


def test_refresh_returns_the_account_and_the_workspaces_it_can_reach(credential_client):
    user_id = _scientist_in_a_lab()
    token = assert_session_cookies(sign_in(credential_client))
    [family] = families(user_id)

    response = refresh_with(credential_client, token)

    assert response.status_code == 200, response.text
    assert (response.json()["roles"], response.json()["active_workspace"]["slug"]) == (
        ["scientist"],
        "lab",
    )
    access = decode_token(response.cookies[JWT_ACCESS_COOKIE], TokenType.ACCESS)
    assert (access.subject, access.session_id) == (user_id, family.id)


def test_refresh_grace_covers_only_the_most_recent_rotation(credential_client):
    user_id = account()
    original = assert_session_cookies(sign_in(credential_client))
    first = assert_session_cookies(refresh_with(credential_client, original))
    assert refresh_with(credential_client, first).status_code == 200

    replayed = refresh_with(credential_client, original)

    assert coded(replayed) == INVALID_REFRESH
    assert [family.revoked_reason for family in families(user_id)] == ["reuse_detected"]


def test_refresh_of_a_revoked_family_clears_both_cookies(credential_client):
    user_id = account()
    family = commit_session(user_id, revoked_reason="logout")
    [row] = families(user_id)
    token = issue_refresh_token(
        user_id, session_id=family, token_id=row.current_token_id, ttl=timedelta(minutes=5)
    )

    response = refresh_with(credential_client, token)

    assert coded(response) == INVALID_REFRESH
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert _attributes(response, JWT_ACCESS_COOKIE)["max-age"] == "0"
    assert _attributes(response, JWT_REFRESH_COOKIE)["max-age"] == "0"


def test_a_refused_sign_in_logs_account_state_without_client_details(credential_client, caplog):
    user_id = account(is_active=False)

    with caplog.at_level("WARNING"):
        response = credential_client.post(
            LOGIN,
            json={"email": "ada@example.com", "password": PASSWORD},
            headers={"X-Real-IP": "198.51.100.4"},
        )

    assert coded(response) == INVALID_CREDENTIALS
    assert "198.51.100.4" not in caplog.text
    assert "active=False" in caplog.text
    assert "verified=True" in caplog.text
    assert str(user_id) in caplog.text
    assert "ada@example.com" not in caplog.text


def test_missing_session_token_warning_omits_the_client_address(login_mode, caplog):
    with TestClient(app, client=("203.0.113.7", 50000)) as client, caplog.at_level("WARNING"):
        response = client.get("/api/auth/me")

    assert response.status_code == 401
    assert "Authentication failed: missing session token" in caplog.text
    assert "203.0.113.7" not in caplog.text
