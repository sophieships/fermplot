"""A reset request, which anyone may send, retires earlier reset links and never an invite."""

import pytest

from tests.factories.access_requests import (
    APPROVE,
    commit_access_request,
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
from tests.factories.users import MEMBER_PASSWORD, commit_user, user_path

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]

FORGOT = "/api/auth/forgot-password"
RESET = "/api/auth/password-reset"
INVITE = "/api/auth/invite"
ACCEPT = "/api/auth/accept-invite"
NEW_PASSWORD = "a-brand-new-password"


def _invite_token(response) -> str:
    assert response.status_code == 200, response.text
    return response.json()["invite_url"].split("token=", 1)[1]


def _reset_token(mail) -> str:
    return mail.call_args.kwargs["text"].split("reset-password?token=", 1)[1].split()[0]


def _forgot(client, email: str = "ada@example.com"):
    response = client.post(FORGOT, json={"email": email})
    assert response.status_code == 202, response.text
    return response


def test_a_reset_request_for_an_invited_address_leaves_the_invite_usable(
    api_client, admin_client, mail
):
    invite = _invite_token(admin_client.post(user_path(commit_user(), "/invite")))

    _forgot(api_client())

    assert admin_client.get(INVITE, params={"token": invite}).status_code == 200
    accepted = admin_client.post(ACCEPT, json={"token": invite, "password": NEW_PASSWORD})
    assert accepted.status_code == 200, accepted.text


def test_a_reset_request_leaves_an_approval_invite_usable(api_client, admin_client, mail):
    approved = admin_client.post(APPROVE.format(commit_access_request()), json={})
    invite = _invite_token(approved)

    _forgot(api_client())

    accepted = admin_client.post(ACCEPT, json={"token": invite, "password": NEW_PASSWORD})
    assert accepted.status_code == 200, accepted.text


def test_a_reset_request_for_an_invited_address_still_retires_the_earlier_reset(
    api_client, admin_client, mail
):
    commit_user()
    anonymous = api_client()
    _forgot(anonymous)
    older = _reset_token(mail)
    _forgot(anonymous)
    newer = _reset_token(mail)

    refused = admin_client.post(RESET, json={"token": older, "password": NEW_PASSWORD})
    assert refused.status_code == 400
    assert refused.json()["detail"] == {"code": "invalid_password_reset"}
    used = admin_client.post(RESET, json={"token": newer, "password": NEW_PASSWORD})
    assert used.status_code == 200, used.text


def test_invited_active_and_unknown_addresses_get_the_same_answer(api_client, mail):
    commit_user("invited@example.com")
    commit_user("active@example.com", password=MEMBER_PASSWORD)
    anonymous = api_client()

    answers = {
        (response.status_code, response.text)
        for response in (
            _forgot(anonymous, "invited@example.com"),
            _forgot(anonymous, "active@example.com"),
            _forgot(anonymous, "nobody@example.com"),
        )
    }

    assert len(answers) == 1
