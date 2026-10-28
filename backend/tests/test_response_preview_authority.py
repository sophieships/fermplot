"""The preview route re-checks live authority in the transactions that admit and deliver."""

import pytest
from fastapi import Depends

from app.core.authorization import require_workspace_role, require_workspace_scientist
from app.models.domain import (
    ScientificPreparationAdmission,
    ScientificPreviewAttempt,
    ScientificWorkspaceControl,
)
from app.schemas.auth import Principal

from tests.preview_fixtures import (
    _consume_on_first_poll,
    _only_preview,
    _post,
    _rows,
    _set_membership,
    previewable as previewable,
)
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.core]

_admitted = require_workspace_role("scientist")
CONTROL_ROWS = (ScientificPreparationAdmission, ScientificPreviewAttempt, ScientificWorkspaceControl)


def test_admission_is_refused_when_membership_is_removed_before_commit(previewable, api_client):
    def membership_removed_after_admission(actor: Principal = Depends(_admitted)) -> Principal:
        _set_membership(previewable.engine, active=False)
        return actor

    before = {model: _rows(previewable.engine, model) for model in CONTROL_ROWS}
    api_client(
        overrides={require_workspace_scientist: membership_removed_after_admission},
        client=previewable.client,
    )
    response = _post(previewable)

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert response.headers["Cache-Control"] == "private, no-store"
    assert {model: _rows(previewable.engine, model) for model in CONTROL_ROWS} == before


def test_release_is_refused_when_membership_is_removed_after_the_child_prepared(
    previewable, monkeypatch, tmp_path
):
    _consume_on_first_poll(
        monkeypatch,
        previewable,
        tmp_path,
        then=lambda: _set_membership(previewable.engine, active=False),
    )
    response = _post(previewable)

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert _only_preview(previewable.engine).payload is not None
