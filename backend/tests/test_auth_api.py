"""Tests for auth principal resolution and the auth API."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.api.session_cookies import JWT_REFRESH_COOKIE
from app.core.auth import (
    INVALID_SESSION_TOKEN_DETAIL,
    JWT_ACCESS_COOKIE,
    MISSING_SESSION_TOKEN_DETAIL,
    PRINCIPAL_DEACTIVATED_DETAIL,
    require_auth,
)
from app.core.tokens import (
    issue_access_token,
    issue_refresh_token,
)
from app.db.database import get_db
from app.db.seeds.workspaces import PERSONAS_BY_KEY
from app.main import app
from app.models.domain import User, UserRole, UserSession
from tests.delegated_fixtures import _mint
from tests.delegated_fixtures import delegated as delegated
from tests.factories.users import commit_user, session_authorization
from tests.identity_doubles import ROLE_IDS, FakeIdentityDB
from tests.password_fixtures import suite_password_hash


def _cookie_header(cookies: dict[str, str] | None) -> list[tuple[bytes, bytes]]:
    if not cookies:
        return []
    return [(b"cookie", "; ".join(f"{name}={value}" for name, value in cookies.items()).encode())]


@pytest.fixture
def auth_client(api_client):
    return api_client()


@pytest.mark.core
@pytest.mark.parametrize(
    ("mode", "env", "expected"),
    [
        ("jwt", "production", {"mode": "jwt", "privacy_notice_url": None}),
        ("disabled", "development", {"mode": "disabled", "privacy_notice_url": None}),
    ],
)
def test_get_auth_mode_works_before_sign_in(monkeypatch, api_client, mode, env, expected):
    monkeypatch.setenv("AUTH_MODE", mode)
    monkeypatch.setenv("ENV", env)
    monkeypatch.delenv("PRIVACY_NOTICE_URL", raising=False)

    response = api_client().get("/api/auth/mode")

    assert response.status_code == 200
    assert response.json() == expected


def test_auth_mode_gives_the_privacy_notice_link(monkeypatch, api_client):
    monkeypatch.setenv("PRIVACY_NOTICE_URL", "https://example.org/privacy")

    response = api_client().get("/api/auth/mode")

    assert response.json()["privacy_notice_url"] == "https://example.org/privacy"


@pytest.mark.parametrize("value", ["example.org/privacy", "javascript:alert(1)", "https://"])
def test_startup_refuses_a_privacy_notice_link_that_is_not_a_web_address(monkeypatch, value):
    monkeypatch.setenv("PRIVACY_NOTICE_URL", value)

    with pytest.raises(RuntimeError, match="PRIVACY_NOTICE_URL"):
        with TestClient(app):
            pass


def test_get_auth_me_requires_auth(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.get("/api/auth/me")

    assert response.status_code == 401
    assert response.json()["detail"] == MISSING_SESSION_TOKEN_DETAIL


@pytest.mark.integration
@pytest.mark.core
def test_unset_mode_accepts_a_jwt_session(requires_postgres, api_client, monkeypatch):
    monkeypatch.delenv("AUTH_MODE", raising=False)
    user_id = commit_user()
    auth = session_authorization(user_id)
    client = api_client()
    assert client.get("/api/auth/mode").json()["mode"] == "jwt"
    response = client.get("/api/auth/me", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(user_id)
    assert response.json()["principal_type"] == "user"


@pytest.mark.core
@pytest.mark.integration
@pytest.mark.parametrize("header", ["X-API-Key", "Authorization"])
@pytest.mark.parametrize("secret", ["unregistered", "fp_" + "z" * 43])
def test_unregistered_credential_is_refused(
    requires_postgres, api_client, jwt_session_mode, monkeypatch, header, secret
):
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    value = f"Bearer {secret}" if header == "Authorization" else secret
    response = api_client().get("/api/runs", headers={header: value})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.core
@pytest.mark.integration
def test_revoked_delegated_credential_is_refused(delegated):
    client, _ = delegated
    secret, issued = _mint(client)
    credential = issued["credential"]
    workspace = {"X-Workspace-ID": credential["workspace_id"]}
    headers = {**workspace, "X-API-Key": secret}
    assert client.get("/api/runs", headers=headers).status_code == 200

    revoked = client.post(
        f"/api/api-tokens/{credential['id']}/revoke",
        headers=workspace,
    )
    assert revoked.status_code == 200, revoked.text
    response = client.get("/api/runs", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": {"code": "invalid_token"}}


JWT_TEST_SECRET = "session-token-secret-of-sufficient-length"


@pytest.fixture
def jwt_mode(monkeypatch: pytest.MonkeyPatch):
    """Configure JWT authentication with a usable signing secret."""
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("JWT_SECRET", JWT_TEST_SECRET)


def _make_user(is_active: bool = True) -> User:
    return User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        is_active=is_active,
    )


@pytest.mark.parametrize(
    ("make_token", "detail"),
    [
        pytest.param(None, MISSING_SESSION_TOKEN_DETAIL, id="no-token"),
        pytest.param(
            lambda: issue_access_token(uuid4(), ttl=timedelta(seconds=-1)),
            INVALID_SESSION_TOKEN_DETAIL,
            id="expired-access-token",
        ),
        pytest.param(
            lambda: issue_refresh_token(uuid4(), session_id=uuid4()),
            INVALID_SESSION_TOKEN_DETAIL,
            id="refresh-token-as-access-token",
        ),
    ],
)
def test_require_auth_rejects_an_unusable_session_token(
    jwt_mode, make_token, detail: str, http_request
):
    cookies = {JWT_ACCESS_COOKIE: make_token()} if make_token else None

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(path="/api/auth/me", headers=_cookie_header(cookies)),
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == detail
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_require_auth_rejects_a_token_for_an_unknown_user(jwt_mode, http_request):
    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(
                path="/api/auth/me",
                headers=_cookie_header({JWT_ACCESS_COOKIE: issue_access_token(uuid4())}),
            ),
            authorization=None,
            db=_credentials_db(None),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


def test_require_auth_rejects_a_deactivated_user(jwt_mode, http_request):
    user = _make_user(is_active=False)

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(
                path="/api/auth/me",
                headers=_cookie_header({JWT_ACCESS_COOKIE: issue_access_token(user.id)}),
            ),
            authorization=None,
            db=_credentials_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == PRINCIPAL_DEACTIVATED_DETAIL
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_require_auth_reports_an_unreadable_identity_store(jwt_mode, http_request):
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(
                path="/api/auth/me",
                headers=_cookie_header({JWT_ACCESS_COOKIE: issue_access_token(uuid4())}),
            ),
            authorization=None,
            db=db,
        )

    assert exc_info.value.status_code == 503


def test_require_auth_rejects_an_unsigned_token(jwt_mode, http_request):
    user = _make_user()
    unsigned = jwt.encode(
        {
            "sub": str(user.id),
            "typ": "access",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
            "jti": "unsigned",
        },
        key="",
        algorithm="none",
    )

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(
                path="/api/auth/me", headers=_cookie_header({JWT_ACCESS_COOKIE: unsigned})
            ),
            authorization=None,
            db=_credentials_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


LOGIN_PASSWORD = "correct-horse-battery-staple"


def _credentials_db(user, roles=None, sessions=None):
    role_rows = [UserRole(user_id=user.id, role_id=ROLE_IDS[role]) for role in roles or []]
    identity = FakeIdentityDB(users=[user] if user is not None else [], user_roles=role_rows)
    identity.tables[UserSession] = list(sessions or [])
    return MagicMock(wraps=identity)


def _make_credentialed_user(is_active: bool = True) -> User:
    return User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        password_hash=suite_password_hash(LOGIN_PASSWORD),
        is_active=is_active,
    )


def _set_cookie_names(response) -> set[str]:
    """Return the names of the cookies this response sets."""
    return {header.split("=", 1)[0] for header in response.headers.get_list("set-cookie")}


def _cookie_attributes(response, name: str) -> dict[str, str]:
    """Return one Set-Cookie header's attributes keyed by lower-cased name, values verbatim."""
    for header in response.headers.get_list("set-cookie"):
        if header.split("=", 1)[0] != name:
            continue
        attributes: dict[str, str] = {}
        for part in header.split(";")[1:]:
            key, _, value = part.strip().partition("=")
            attributes[key.lower()] = value
        return attributes
    raise AssertionError(f"Response set no {name} cookie")


def test_login_is_unavailable_outside_jwt_mode(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == {"code": "session_login_unavailable"}


def test_logout_succeeds_without_a_session(auth_client: TestClient, jwt_mode):
    response = auth_client.post("/api/auth/logout")

    assert response.status_code == 204


def test_logout_with_a_dead_refresh_cookie_still_answers_204(auth_client: TestClient, jwt_mode):
    db = _credentials_db(None, sessions=[])
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/logout",
        headers=_refresh_cookie(
            issue_refresh_token(uuid4(), session_id=uuid4(), ttl=timedelta(seconds=-1))
        ),
    )

    assert response.status_code == 204
    db.commit.assert_not_called()


def test_login_refuses_a_cross_origin_browser_request(auth_client: TestClient, jwt_mode):
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}
    assert _set_cookie_names(response) == set()


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Origin": "null"}, id="opaque-origin"),
        pytest.param({"Referer": "https://evil.example/steal"}, id="cross-origin-referer"),
    ],
)
def test_login_refuses_an_untrusted_browsing_context(
    auth_client: TestClient,
    jwt_mode,
    headers: dict[str, str],
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
        headers=headers,
    )

    assert response.status_code == 403


def _refresh_cookie(token: str) -> dict[str, str]:
    """Send one refresh cookie explicitly; in the jar a seeded and a rotated cookie collide."""
    return {"Cookie": f"{JWT_REFRESH_COOKIE}={token}"}


def test_refresh_clears_both_cookies_on_an_expired_token(
    auth_client: TestClient,
    jwt_mode,
):
    expired = issue_refresh_token(uuid4(), session_id=uuid4(), ttl=timedelta(seconds=-1))
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(expired))

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_refresh_token"}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert _cookie_attributes(response, JWT_ACCESS_COOKIE)["max-age"] == "0"
    cleared_refresh = _cookie_attributes(response, JWT_REFRESH_COOKIE)
    assert cleared_refresh["max-age"] == "0"
    assert cleared_refresh["path"] == "/api/auth"


@pytest.mark.parametrize(
    "make_headers",
    [
        pytest.param(dict, id="no-refresh-cookie"),
        pytest.param(
            lambda: _refresh_cookie(issue_access_token(uuid4())),
            id="access-token-in-the-refresh-cookie",
        ),
    ],
)
def test_refresh_refuses_a_request_without_a_refresh_token(
    auth_client: TestClient,
    jwt_mode,
    make_headers,
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/refresh", headers=make_headers())

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_refresh_token"}


def test_refresh_is_unavailable_outside_jwt_mode(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/refresh")

    assert response.status_code == 503


@pytest.mark.parametrize(
    "submitted",
    ["not-an-address", "has space@example.com", "newline@example.com\nSign-in refused for"],
)
def test_login_refuses_a_value_that_cannot_be_an_account_address(
    auth_client: TestClient,
    jwt_mode,
    submitted: str,
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": submitted, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 422


def test_login_refuses_an_unknown_field(auth_client: TestClient, jwt_mode):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD, "admin": True},
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Referer": "/dashboard"}, id="relative-referer"),
        pytest.param({"Referer": "about:client"}, id="non-http-referer"),
        pytest.param({"Referer": "not a url at all"}, id="unparseable-referer"),
    ],
)
def test_login_refuses_a_browsing_context_with_no_readable_origin(
    auth_client: TestClient,
    jwt_mode,
    headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    with caplog.at_level("WARNING"):
        response = auth_client.post(
            "/api/auth/login",
            json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
            headers=headers,
        )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}
    assert "no readable origin" in caplog.text


SIGN_IN_SECRET = "Correct-Horse-Battery-Staple"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            {"data": {"email": "scientist@example.com", "password": SIGN_IN_SECRET}},
            id="form-encoded",
        ),
        pytest.param(
            {"json": [{"email": "scientist@example.com", "password": SIGN_IN_SECRET}]},
            id="list-of-objects",
        ),
        pytest.param({"json": [SIGN_IN_SECRET]}, id="list-of-bare-strings"),
    ],
)
def test_a_rejected_sign_in_body_does_not_echo_the_password(
    auth_client: TestClient,
    jwt_mode,
    body: dict,
):
    """A body-level failure hands pydantic the raw string, which is the whole credential."""
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/login", **body)

    assert response.status_code == 422
    assert SIGN_IN_SECRET not in response.text


def test_a_deactivated_dev_persona_is_not_resolved(monkeypatch: pytest.MonkeyPatch, http_request):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    persona = PERSONAS_BY_KEY["developer"]
    deactivated = User(
        id=persona.id,
        email=persona.email,
        display_name=persona.display_name,
        is_active=False,
    )

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(path="/api/auth/me"),
            authorization=None,
            db=_credentials_db(deactivated),
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == {"code": "development_persona_unavailable"}
