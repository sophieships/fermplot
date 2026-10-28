"""Preview control transactions: refusals, cancellation, payload clearing and no receipts."""

import threading
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import utc_now
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    ScientificPreparationAdmission,
    ScientificPreviewAttempt,
)
from app.services import response_preview as service
from app.services.scientific_admission import lock_workspace_control

from tests.preview_fixtures import (
    _admit,
    _claim_with_child,
    _consume_on_first_poll,
    _holding,
    _only_preview,
    _post,
    _rows,
    previewable as previewable,
    unanswered_budget as unanswered_budget,
)
from tests.response_fixtures import _spec, responses as responses

pytestmark = pytest.mark.integration

PREVIEW_ROWS = (ScientificPreparationAdmission, ScientificPreviewAttempt)


def _disable_responses(monkeypatch):
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")


def test_a_disabled_capability_refuses_admission_without_rows(previewable, monkeypatch):
    _disable_responses(monkeypatch)
    response = _post(previewable)
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "capability_unavailable"
    assert [_rows(previewable.engine, model) for model in PREVIEW_ROWS] == [0, 0]


def test_a_disabled_capability_at_release_withholds_the_payload(
    previewable, monkeypatch, tmp_path
):
    _consume_on_first_poll(
        monkeypatch, previewable, tmp_path, then=lambda: _disable_responses(monkeypatch)
    )
    response = _post(previewable)
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "capability_unavailable"
    assert "snapshot" not in response.text
    assert _only_preview(previewable.engine).payload is not None


def test_an_exhausted_principal_allowance_is_a_429_without_a_preview(previewable):
    _admit(previewable, 2)
    with Session(previewable.engine) as db:
        _claim_with_child(db)
        db.commit()
    response = _post(previewable)
    assert response.status_code == 429, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["scope"]) == ("preparation_concurrency_exceeded", "principal")
    assert response.headers["Cache-Control"] == "private, no-store"
    assert _rows(previewable.engine, ScientificPreviewAttempt) == 2


def _disconnected(monkeypatch):
    async def disconnected(_request):
        return True

    monkeypatch.setattr(Request, "is_disconnected", disconnected)


def test_a_caller_disconnect_cancels_the_preview(previewable, monkeypatch):
    _disconnected(monkeypatch)
    response = _post(previewable)
    assert response.status_code == 499, response.text
    assert response.json()["detail"] == {"code": "preview_cancelled"}
    preview = _only_preview(previewable.engine)
    assert preview.cancel_requested_at is not None and preview.claimed_at is None


def test_a_withheld_release_commits_the_payload_clear(previewable, monkeypatch, tmp_path):
    _consume_on_first_poll(monkeypatch, previewable, tmp_path, exit_confirmed=False)
    response = _post(previewable)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == {"code": "preview_containment_unproven"}
    assert _only_preview(previewable.engine).payload is None


def _control_row(engine) -> None:
    with Session(engine) as db:
        lock_workspace_control(db, DEVELOPMENT_SANDBOX_ID)
        db.commit()


HOLD_CONTROL_ROW = (
    "SELECT workspace_id FROM scientific_workspace_control"
    " WHERE workspace_id = :workspace FOR UPDATE"
)


def test_admission_waits_behind_a_held_workspace_control_row(previewable, unanswered_budget):
    _control_row(previewable.engine)
    with _holding(previewable.engine, HOLD_CONTROL_ROW, workspace=DEVELOPMENT_SANDBOX_ID) as holder:
        released = []

        def release():
            holder.commit()
            released.append(utc_now())

        timer = threading.Timer(1.0, release)
        timer.start()
        response = _post(previewable)
        timer.join()
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == {"code": "preview_runtime_unavailable"}
    assert _only_preview(previewable.engine).created_at < released[0]


def test_no_preview_outcome_writes_a_receipt_or_audit_row(
    previewable, monkeypatch, tmp_path, unanswered_budget
):
    trace = (CommandReceipt, AuditLog)
    before = [_rows(previewable.engine, model) for model in trace]
    uncovered = _spec(previewable.catalogue)
    uncovered["input"]["metric_id"] = str(uuid4())
    assert _post(previewable, spec=uncovered).status_code == 409
    assert _post(previewable).status_code == 503
    monkeypatch.setattr(service, "_POLICY", FAMILY_POLICIES["preview"])
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    assert _post(previewable).status_code == 200
    assert [_rows(previewable.engine, model) for model in trace] == before
