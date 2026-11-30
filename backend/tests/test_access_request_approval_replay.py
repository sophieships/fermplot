"""An approval sent again with its idempotency key replays the committed answer."""

import pytest

from tests.factories.access_requests import (
    APPROVE,
    commit_access_request,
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
from tests.platform_route_support import refusal

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]

KEY = {"Idempotency-Key": "approve-ada-0001"}
OPTIONS = {"grant_demo_workspace": False, "workspace_name": "Babbage Works"}


def test_a_replayed_approval_returns_the_same_invite_and_writes_nothing(admin_client, mail):
    request_id = commit_access_request()
    first = admin_client.post(APPROVE.format(request_id), json=OPTIONS, headers=KEY)
    assert first.status_code == 200, first.text
    approved = decision_state(request_id)

    replay = admin_client.post(APPROVE.format(request_id), json=OPTIONS, headers=KEY)

    assert (replay.status_code, replay.json()) == (200, first.json())
    assert replay.headers["Command-Replayed"] == "true"
    assert "Command-Replayed" not in first.headers
    assert decision_state(request_id) == approved
    mail.assert_called_once()


def test_the_key_with_other_options_is_a_mismatch(admin_client, mail):
    request_id = commit_access_request()
    assert (
        admin_client.post(APPROVE.format(request_id), json=OPTIONS, headers=KEY).status_code == 200
    )
    approved = decision_state(request_id)

    response = admin_client.post(
        APPROVE.format(request_id), json={**OPTIONS, "platform_admin": True}, headers=KEY
    )

    assert refusal(response) == (409, "idempotency_key_mismatch")
    assert decision_state(request_id) == approved


def test_another_key_after_approval_is_still_a_repeated_decision(admin_client, mail):
    request_id = commit_access_request()
    assert (
        admin_client.post(APPROVE.format(request_id), json=OPTIONS, headers=KEY).status_code == 200
    )

    response = admin_client.post(
        APPROVE.format(request_id), json=OPTIONS, headers={"Idempotency-Key": "approve-ada-0002"}
    )

    assert refusal(response) == (409, "email_already_exists")
