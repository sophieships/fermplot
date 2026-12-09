"""Access-request decisions require a live session at admission."""

import pytest

from tests.factories.access_requests import (
    APPROVE,
    DECLINE,
    commit_access_request,
    decision_state,
)
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    mail as mail,
)
from tests.factories.users import commit_session, session_authorization

pytestmark = [
    pytest.mark.integration,
    pytest.mark.core,
    pytest.mark.usefixtures("jwt_session_mode"),
]

DECISIONS = pytest.mark.parametrize("decision", [APPROVE, DECLINE], ids=["approve", "decline"])


@DECISIONS
def test_a_revoked_session_of_an_active_admin_cannot_decide(api_client, admin, mail, decision):
    request_id = commit_access_request()
    session_id = commit_session(admin.id, revoked_reason="logout")
    headers = {"Authorization": session_authorization(admin.id, session_id=session_id)}
    before = decision_state(request_id)

    response = api_client().post(decision.format(request_id), headers=headers)

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid session token"}
    assert decision_state(request_id) == before
    mail.assert_not_called()
