"""A preview cannot deliver a worker's payload after authority is lost."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.authorization import require_workspace_role, require_workspace_scientist
from app.core.clock import utc_now
from app.db.seeds.workspaces import DEVELOPER_USER_ID
from app.models.domain import (
    UserSession,
)
from app.schemas.auth import Principal
from tests.factories.users import revoke_family
from tests.preview_fixtures import (
    _consume_on_first_poll,
    _only_preview,
    _post,
    _set_membership,
)
from tests.preview_fixtures import (
    previewable as previewable,
)
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.core]

_admitted = require_workspace_role("scientist")


def _assert_hidden(response) -> None:
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}


def test_release_is_refused_when_membership_is_removed_after_the_child_prepared(
    previewable, monkeypatch, tmp_path
):
    _consume_on_first_poll(
        monkeypatch,
        previewable,
        tmp_path,
        then=lambda: _set_membership(previewable.engine, active=False),
    )
    _assert_hidden(_post(previewable))
    assert _only_preview(previewable.engine).payload is None


def test_a_membership_removed_while_the_child_runs_is_a_generic_404(
    previewable, monkeypatch, tmp_path
):
    _consume_on_first_poll(
        monkeypatch,
        previewable,
        tmp_path,
        before=lambda: _set_membership(previewable.engine, active=False),
    )
    _assert_hidden(_post(previewable))
    assert _only_preview(previewable.engine).payload is None


def test_release_withholds_output_when_the_session_signs_out_after_the_child_prepared(
    previewable, api_client, monkeypatch, tmp_path
):
    session_id = uuid4()
    with Session(previewable.engine) as db:
        db.add(UserSession(id=session_id, user_id=DEVELOPER_USER_ID, current_token_id="preview"))
        db.commit()

    def session_principal(actor: Principal = Depends(_admitted)) -> Principal:
        return actor.model_copy(
            update={
                "credential_type": "session",
                "session_id": session_id,
                "credential_expires_at": utc_now() + timedelta(hours=1),
            }
        )

    def sign_out():
        with Session(previewable.engine) as db:
            revoke_family(db, session_id)
            db.commit()

    api_client(
        overrides={require_workspace_scientist: session_principal}, client=previewable.client
    )
    _consume_on_first_poll(monkeypatch, previewable, tmp_path, then=sign_out)
    response = _post(previewable)

    assert response.status_code == 401, response.text
    assert response.json() == {"detail": {"code": "credential_revoked"}}
    assert _only_preview(previewable.engine).payload is None
