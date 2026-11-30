"""Invite and reset links die when a newer link is issued, the account is deactivated or one is used."""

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
from tests.factories.users import MEMBER_PASSWORD, commit_user, identity_state, user_path

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]

FORGOT = "/api/auth/forgot-password"
RESET = "/api/auth/password-reset"
INVITE = "/api/auth/invite"
ACCEPT = "/api/auth/accept-invite"
NEW_PASSWORD = "a-brand-new-password"


def _token(response) -> str:
    assert response.status_code == 200, response.text
    return response.json()["invite_url"].split("token=", 1)[1]


def _invite(client, user_id) -> str:
    return _token(client.post(user_path(user_id, "/invite")))


def _reset(client, mail) -> str:
    assert client.post(FORGOT, json={"email": "ada@example.com"}).status_code == 202
    return mail.call_args.kwargs["text"].split("reset-password?token=", 1)[1].split()[0]


def test_a_resent_invite_retires_the_first_link(admin_client, mail):
    user_id = commit_user()
    first, second = _invite(admin_client, user_id), _invite(admin_client, user_id)

    assert admin_client.get(INVITE, params={"token": first}).json()["detail"] == {
        "code": "invalid_invite"
    }
    refused = admin_client.post(ACCEPT, json={"token": first, "password": NEW_PASSWORD})
    assert refused.status_code == 400
    accepted = admin_client.post(ACCEPT, json={"token": second, "password": NEW_PASSWORD})
    assert accepted.status_code == 200, accepted.text


def test_deactivating_and_reactivating_retires_an_earlier_reset_link(admin_client, mail):
    user_id = commit_user(password=MEMBER_PASSWORD)
    token = _reset(admin_client, mail)

    for is_active in (False, True):
        response = admin_client.patch(user_path(user_id), json={"is_active": is_active})
        assert response.status_code == 200, response.text

    assert admin_client.get(RESET, params={"token": token}).status_code == 400
    response = admin_client.post(RESET, json={"token": token, "password": NEW_PASSWORD})
    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_password_reset"}


def test_a_newer_reset_link_retires_the_older_one_and_using_it_retires_itself(admin_client, mail):
    commit_user(password=MEMBER_PASSWORD)
    older = _reset(admin_client, mail)
    newer = _reset(admin_client, mail)

    assert admin_client.get(RESET, params={"token": older}).status_code == 400
    used = admin_client.post(RESET, json={"token": newer, "password": NEW_PASSWORD})
    assert used.status_code == 200, used.text
    assert (
        admin_client.post(
            RESET, json={"token": newer, "password": "another-new-password"}
        ).status_code
        == 400
    )


def test_forgot_password_mails_a_link_only_to_an_active_account(admin_client, mail):
    user_id = commit_user(password=MEMBER_PASSWORD)
    assert admin_client.post(FORGOT, json={"email": "  Ada@Example.COM "}).status_code == 202
    sent = mail.call_args.kwargs
    assert (sent["to"], sent["subject"]) == ("ada@example.com", "Reset your fermPlot password")
    token = sent["text"].split("https://beta.example/reset-password?token=", 1)[1].split()[0]
    assert admin_client.get(RESET, params={"token": token}).json() == {
        "email": "ada@example.com",
        "display_name": "Ada Lovelace",
    }

    assert admin_client.patch(user_path(user_id), json={"is_active": False}).status_code == 200
    mail.reset_mock()
    assert admin_client.post(FORGOT, json={"email": "ada@example.com"}).status_code == 202
    mail.assert_not_called()


def test_inviting_an_account_with_a_password_is_refused(admin_client, mail):
    user_id = commit_user(password=MEMBER_PASSWORD)
    before = identity_state()

    response = admin_client.post(user_path(user_id, "/invite"))

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "user_has_password"}
    assert identity_state() == before
    mail.assert_not_called()


def test_a_replayed_approval_link_redeems_until_a_newer_link_is_issued(admin_client, mail):
    path, key = APPROVE.format(commit_access_request()), {"Idempotency-Key": "approve-ada-0001"}
    approved = admin_client.post(path, json={}, headers=key)
    replayed = admin_client.post(path, json={}, headers=key)
    assert replayed.headers["Command-Replayed"] == "true"
    assert admin_client.get(INVITE, params={"token": _token(replayed)}).status_code == 200

    resent = _invite(admin_client, approved.json()["user"]["id"])
    stale = _token(admin_client.post(path, json={}, headers=key))
    assert admin_client.get(INVITE, params={"token": stale}).status_code == 400
    accepted = admin_client.post(ACCEPT, json={"token": resent, "password": NEW_PASSWORD})
    assert accepted.status_code == 200, accepted.text
