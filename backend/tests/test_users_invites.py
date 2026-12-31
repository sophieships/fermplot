"""An admin-issued invite link, and the first password an admin sets instead."""

import pytest

from app.core.passwords import verify_password
from app.db.database import SessionLocal
from app.models.domain import User
from app.services.access_requests import resolve_invite
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    mail as mail,
)
from tests.factories.users import (
    MEMBER_PASSWORD,
    commit_user,
    user_audit_rows,
    user_path,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]


def test_an_account_without_a_password_gets_a_mailed_link_or_a_first_password(admin_client, mail):
    user_id = commit_user()

    response = admin_client.post(user_path(user_id, "/invite"))

    assert response.status_code == 200, response.text
    invite_url = response.json()["invite_url"]
    assert invite_url.startswith("https://beta.example/invite/accept?token=")
    with SessionLocal() as db:
        assert resolve_invite(db, invite_url.split("token=", 1)[1]).id == user_id
    mail.assert_called_once()
    assert mail.call_args.kwargs["to"] == "ada@example.com"
    [row] = user_audit_rows()
    assert row.after_json["event"] == "invite_issued"
    assert row.after_json["expires_at"] is not None
    assert row.target_id == str(user_id)

    password = admin_client.patch(user_path(user_id), json={"password": MEMBER_PASSWORD})
    assert password.status_code == 200, password.text
    with SessionLocal() as db:
        stored = db.get_one(User, user_id).password_hash
    assert stored is not None and verify_password(MEMBER_PASSWORD, stored)
