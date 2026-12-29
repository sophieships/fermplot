"""Self-service password reset: the link, what it may do, and the endpoints."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from app.core.tokens import (
    TokenType,
    decode_token,
    issue_invite_token,
    issue_password_reset_token,
)
from app.db.database import SessionLocal
from app.models.domain import User
from app.services.password_reset import (
    InvalidPasswordResetError,
    issue_password_reset,
    resolve_password_reset,
)
from tests.factories.access_requests import mail as mail
from tests.factories.credentials import credential_state, store_hash, stored_hash
from tests.factories.users import commit_user, set_password

pytestmark = pytest.mark.usefixtures("jwt_session_mode")

FORGOT = "/api/auth/forgot-password"
RESET = "/api/auth/password-reset"
PASSWORD = "a-perfectly-good-password"
STORED_HASH = "$argon2id$stored"
STORED_HASH_FINGERPRINT = "a993fce7fb29da71"
NO_PASSWORD_FINGERPRINT = "e3b0c44298fc1c14"
UNTRUSTED = {"Origin": "https://evil.example"}


def _account(**options) -> UUID:
    user_id = commit_user(**options)
    store_hash(user_id, STORED_HASH)
    return user_id


def _issue(user_id: UUID):
    with SessionLocal() as db:
        return issue_password_reset(db.get_one(User, user_id))


def _resolve(token: str) -> UUID:
    with SessionLocal() as db:
        return resolve_password_reset(db, token).id


@pytest.mark.integration
def test_issue_password_reset_binds_the_current_credential_for_an_hour(requires_postgres):
    user_id = _account()

    issued = _issue(user_id)

    assert _resolve(issued.token) == user_id
    # `iat` is whole seconds, so the reported expiry may lead the claim by <1 s.
    claims = decode_token(issued.token, TokenType.PASSWORD_RESET)
    assert claims.expires_at - claims.issued_at == timedelta(hours=1)
    assert abs(issued.expires_at - claims.expires_at) < timedelta(seconds=2)


@pytest.mark.core
@pytest.mark.integration
@pytest.mark.parametrize(
    "state", ["used", "superseded", "inactive", "unknown", "invite", "expired", "garbage"]
)
def test_an_unusable_link_is_refused_and_changes_nothing(requires_postgres, api_client, state):
    user_id = _account(is_active=state != "inactive")
    token = _issue(user_id).token
    if state == "used":
        set_password(user_id, PASSWORD)
    elif state == "superseded":
        with SessionLocal() as db:
            db.get_one(User, user_id).reset_generation += 1
            db.commit()
    elif state == "unknown":
        token = issue_password_reset_token(
            uuid4(), password_fingerprint=STORED_HASH_FINGERPRINT, link_generation=0
        )
    elif state == "invite":
        token = issue_invite_token(
            user_id, password_fingerprint=STORED_HASH_FINGERPRINT, link_generation=0
        )
    elif state == "expired":
        token = issue_password_reset_token(
            user_id,
            password_fingerprint=STORED_HASH_FINGERPRINT,
            link_generation=0,
            ttl=timedelta(seconds=-1),
        )
    elif state == "garbage":
        token = "garbage"
    before = credential_state()
    client = api_client()

    with pytest.raises(InvalidPasswordResetError):
        _resolve(token)
    responses = [
        client.get(RESET, params={"token": token}),
        client.post(RESET, json={"token": token, "password": "another-good-password"}),
    ]

    for response in responses:
        assert response.status_code == 400, response.text
        assert response.json() == {"detail": {"code": "invalid_password_reset"}}
    assert credential_state() == before


@pytest.mark.integration
def test_issue_password_reset_works_for_an_account_without_a_password(requires_postgres):
    user_id = commit_user()

    assert _resolve(_issue(user_id).token) == user_id


@pytest.mark.core
@pytest.mark.integration
@pytest.mark.parametrize("holder", ["unknown address", "deactivated account"])
def test_forgot_password_answers_202_and_sends_nothing_for_unusable_addresses(
    requires_postgres, api_client, mail, holder
):
    if holder == "deactivated account":
        _account(is_active=False)
    before = credential_state()

    response = api_client().post(FORGOT, json={"email": "ada@example.com"})

    assert response.status_code == 202
    assert response.json() == {"status": "received"}
    mail.assert_not_called()
    assert credential_state() == before


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="no email"),
        pytest.param({"email": "not-an-address"}, id="not an address"),
        pytest.param({"email": "ada@example.com", "extra": 1}, id="unknown field"),
    ],
)
def test_forgot_password_refuses_a_malformed_body(api_client, mail, payload: dict):
    response = api_client().post(FORGOT, json=payload)

    assert response.status_code == 422
    mail.assert_not_called()


@pytest.mark.core
def test_forgot_password_refuses_a_cross_origin_browser_request(api_client, mail):
    response = api_client().post(FORGOT, json={"email": "ada@example.com"}, headers=UNTRUSTED)

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}
    mail.assert_not_called()


@pytest.mark.integration
def test_get_password_reset_previews_the_account(requires_postgres, api_client):
    token = _issue(_account()).token

    response = api_client().get(RESET, params={"token": token})

    assert response.status_code == 200, response.text
    assert response.json() == {"email": "ada@example.com", "display_name": "Ada Lovelace"}


@pytest.mark.core
@pytest.mark.integration
def test_reset_password_refuses_a_cross_origin_browser_request(requires_postgres, api_client):
    user_id = _account()
    token = _issue(user_id).token

    response = api_client().post(
        RESET, json={"token": token, "password": PASSWORD}, headers=UNTRUSTED
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}
    assert stored_hash(user_id) == STORED_HASH


def test_password_reset_routes_need_session_mode(api_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    client = api_client()
    token = issue_password_reset_token(
        uuid4(), password_fingerprint=STORED_HASH_FINGERPRINT, link_generation=0
    )

    responses = [
        client.post(FORGOT, json={"email": "ada@example.com"}),
        client.get(RESET, params={"token": token}),
        client.post(RESET, json={"token": token, "password": PASSWORD}),
    ]

    assert [response.status_code for response in responses] == [503, 503, 503]
