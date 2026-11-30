"""Admin users writes that would leave the demo account unsafe to serve."""

import pytest

from app.core.demo_access import resolve_demo_account
from app.db.database import SessionLocal
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    commit_workspace,
)
from tests.factories.access_requests import (
    mail as mail,
)
from tests.factories.credentials import commit_demo_account
from tests.factories.users import identity_state, user_path

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]

WRITES = {
    "invite": lambda client, demo_id: client.post(user_path(demo_id, "/invite")),
    "password": lambda client, demo_id: client.patch(
        user_path(demo_id), json={"password": "a-password-for-the-demo"}
    ),
    "second_membership": lambda client, demo_id: client.post(
        user_path(demo_id, "/memberships"),
        json={"workspace_id": str(commit_workspace("annex", "Annex")), "role": "viewer"},
    ),
}


@pytest.mark.parametrize("write", list(WRITES))
def test_a_write_that_would_make_the_demo_account_unsafe_is_refused(
    admin_client, mail, monkeypatch, write
):
    demo_id = commit_demo_account(monkeypatch)
    send = WRITES[write]
    before = identity_state()

    response = send(admin_client, demo_id)

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "demo_account"}
    assert identity_state() == before
    mail.assert_not_called()
    with SessionLocal() as db:
        assert resolve_demo_account(db).id == demo_id
