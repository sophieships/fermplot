"""An access-request decision re-checks live platform authority and holds it until commit (#1365)."""

import pytest
from fastapi import Depends

from app.api.endpoints import access_requests as access_requests_endpoint
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.schemas.auth import Principal
from tests.factories.access_requests import (
    APPROVE,
    DECLINE,
    admin as admin,
    commit_access_request,
    decision_state,
    mail as mail,
)
from tests.factories.platform_admins import commit_platform_admin
from tests.platform_route_support import (
    ADMIN_REQUIRED,
    REVOKED,
    admit_then_revoke,
    expiring_in_command,
    refusal,
)

pytestmark = [pytest.mark.integration, pytest.mark.core, pytest.mark.usefixtures("jwt_session_mode")]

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
def test_session_expiry_after_staging_commits_nothing(
    api_client, admin, mail, monkeypatch, decision
):
    expiring = expiring_in_command(
        monkeypatch, access_requests_endpoint, admin, name="record_access_request_decided"
    )
    request_id = commit_access_request()
    before = decision_state(request_id)

    response = api_client(principal=expiring).post(decision.format(request_id))

    assert refusal(response) == REVOKED
    assert decision_state(request_id) == before
    mail.assert_not_called()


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
