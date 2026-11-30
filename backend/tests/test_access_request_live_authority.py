"""An access-request decision re-checks live platform authority and holds it until commit (#1365)."""

import pytest
from fastapi import Depends
from sqlalchemy import select

from app.api.endpoints import access_requests as access_requests_endpoint
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.models.domain import AccessRequest
from app.schemas.auth import Principal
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
from tests.factories.platform_admins import commit_platform_admin
from tests.platform_route_support import (
    ADMIN_REQUIRED,
    REVOKED,
    Race,
    admit_then_revoke,
    before_call,
    refusal,
    revocation,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.core,
    pytest.mark.usefixtures("jwt_session_mode"),
]

DECISIONS = pytest.mark.parametrize("decision", [APPROVE, DECLINE], ids=["approve", "decline"])


def _refused_after_losing(api_client, admin: Principal, decision: str, kind: str):
    request_id = commit_access_request()
    baseline = []
    revoke = admit_then_revoke(kind)

    def dependency(actor: Principal = Depends(require_auth)) -> Principal:
        revoke(actor)
        baseline.append(decision_state(request_id))
        return actor

    client = api_client(principal=admin, overrides={require_platform_admin: dependency})
    response = client.post(decision.format(request_id))
    return refusal(response), baseline == [decision_state(request_id)]


@DECISIONS
@pytest.mark.parametrize(
    "kind, expected",
    [("deactivated", REVOKED), ("grant_removed", ADMIN_REQUIRED)],
    ids=["deactivated", "grant_removed"],
)
def test_access_request_decision_is_refused_when_platform_authority_is_lost_before_commit(
    api_client, admin, mail, decision, kind, expected
):
    assert _refused_after_losing(api_client, admin, decision, kind) == (expected, True)
    mail.assert_not_called()


@DECISIONS
def test_a_revoked_session_of_an_active_admin_cannot_decide(api_client, admin, mail, decision):
    assert _refused_after_losing(api_client, admin, decision, "session_revoked") == (REVOKED, True)
    mail.assert_not_called()


@DECISIONS
def test_a_sign_out_waits_for_the_decision_to_commit(
    api_client, admin, mail, monkeypatch, decision
):
    request_id = commit_access_request()
    race = Race(
        revocation("session_revoked", admin),
        lambda db: db.scalar(select(AccessRequest.status).where(AccessRequest.id == request_id)),
    )
    before_call(
        monkeypatch,
        access_requests_endpoint,
        "record_access_request_decided",
        race.start_and_wait_blocked,
    )

    response = api_client(principal=admin).post(decision.format(request_id))
    race.join()

    assert response.status_code == 200, response.text
    assert race.observed == {APPROVE: "approved", DECLINE: "declined"}[decision]


@DECISIONS
def test_a_service_principal_cannot_decide_an_access_request(
    requires_postgres, api_client, mail, decision
):
    service = commit_platform_admin("Platform Service")
    request_id = commit_access_request()
    before = decision_state(request_id)

    response = api_client(principal=service).post(decision.format(request_id))

    assert refusal(response) == ADMIN_REQUIRED
    assert decision_state(request_id) == before
    mail.assert_not_called()
