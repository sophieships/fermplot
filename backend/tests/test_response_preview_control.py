"""Preview control transactions: refusals, bounded waits, cancellation and no receipts."""

from contextlib import ExitStack, contextmanager
from datetime import timedelta
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.attempt_policies import FAMILY_POLICIES
from app.db.database import engine as request_engine
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    PreviewJob,
    ScientificPreparationAdmission,
)
from app.services import response_preview as service
from app.services.scientific_admission import expire_preparations, lock_workspace_control
from tests.preview_fixtures import (
    HOLD_JOBS,
    _admit,
    _age_admissions,
    _assert_busy,
    _claim_with_backend,
    _consume,
    _consume_on_first_poll,
    _disconnect_when,
    _holding,
    _on_first_poll,
    _only_preview,
    _post,
    _rows,
    claim_preview,
    preview_job,
    publish_undecodable,
)
from tests.preview_fixtures import (
    previewable as previewable,
)
from tests.preview_fixtures import (
    unanswered_budget as unanswered_budget,
)
from tests.response_fixtures import _spec
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

PREVIEW_ROWS = (ScientificPreparationAdmission, PreviewJob)


def _disable_responses(monkeypatch):
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")


def test_a_disabled_capability_refuses_admission_without_rows(previewable, monkeypatch):
    _disable_responses(monkeypatch)
    response = _post(previewable)
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "capability_unavailable"
    assert [_rows(previewable.engine, model) for model in PREVIEW_ROWS] == [0, 0]


def test_a_disabled_capability_leaves_a_queued_preview_unclaimed(previewable, monkeypatch):
    [job_id] = _admit(previewable)
    _disable_responses(monkeypatch)
    assert claim_preview(previewable.engine) is None
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    claimed = claim_preview(previewable.engine)
    assert claimed is not None and claimed.job_id == job_id


def test_a_disabled_capability_at_release_withholds_the_payload(previewable, monkeypatch, tmp_path):
    _consume_on_first_poll(
        monkeypatch, previewable, tmp_path, then=lambda: _disable_responses(monkeypatch)
    )
    response = _post(previewable)
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "capability_unavailable"
    assert _only_preview(previewable.engine).payload is None


def test_an_exhausted_principal_allowance_is_a_429_without_a_preview(previewable):
    _admit(previewable, 2)
    response = _post(previewable)
    assert response.status_code == 429, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["scope"]) == ("preparation_concurrency_exceeded", "principal")
    assert response.headers["Cache-Control"] == "private, no-store"
    assert _rows(previewable.engine, PreviewJob) == 2


def test_a_caller_disconnect_cancels_the_preview(previewable, monkeypatch):
    _disconnect_when(monkeypatch)
    response = _post(previewable)
    assert response.status_code == 499, response.text
    assert response.json()["detail"] == {"code": "preview_cancelled"}
    job = preview_job(previewable.engine)
    assert (job.state, job.attempt_count) == ("cancelled", 0)
    assert job.cancel_requested_at is not None


def test_a_cancelled_unclaimed_preview_frees_its_admission_slot(previewable, monkeypatch):
    _admit(previewable, 1)
    _disconnect_when(monkeypatch)
    assert _post(previewable).status_code == 499
    response = _post(previewable)
    assert response.status_code == 499, response.text


def test_a_cancelled_claimed_preview_keeps_its_admission_for_the_consumer(previewable):
    _admit(previewable, 1)
    claim = claim_preview(previewable.engine)
    with Session(previewable.engine) as db:
        service.cancel_preview(db, claim.workspace_id, claim.job_id)
        db.commit()
        assert db.scalars(select(ScientificPreparationAdmission.finished_at)).one() is None
    assert preview_job(previewable.engine).state == "running"


def test_a_disconnect_whose_cancel_times_out_answers_the_cancel_refusal(previewable, monkeypatch):
    with ExitStack() as stack:
        _disconnect_when(
            monkeypatch,
            first=lambda: stack.enter_context(_holding(previewable.engine, HOLD_JOBS)),
        )
        response = _post(previewable)
    assert response.status_code == 499, response.text
    assert response.json()["detail"] == {"code": "preview_cancelled"}
    job = preview_job(previewable.engine)
    assert (job.state, job.cancel_requested_at) == ("queued", None)


def test_disconnect_after_the_job_succeeded_clears_the_payload_it_never_received(
    previewable, monkeypatch, tmp_path, backdate_row
):
    _disconnect_when(monkeypatch, first=lambda: _consume(previewable, tmp_path))
    response = _post(previewable)
    assert response.status_code == 499, response.text
    assert response.json()["detail"] == {"code": "preview_cancelled"}
    job = preview_job(previewable.engine)
    assert (job.state, job.cancel_requested_at) == ("succeeded", None)
    assert _only_preview(previewable.engine).payload is None
    backdate_row("response_previews", job.id, timedelta(minutes=10), "deadline_at")
    with Session(previewable.engine) as db:
        _age_admissions(db)
        expire_preparations(db)
        db.commit()
    assert [_rows(previewable.engine, model) for model in PREVIEW_ROWS] == [0, 0]


def test_a_withheld_release_commits_the_payload_clear(previewable, monkeypatch):
    def publish_with_a_backend_registered():
        (claim,) = _claim_with_backend(previewable.engine)
        publish_undecodable(previewable.engine, claim, backend_confirmed=False)

    _on_first_poll(monkeypatch, publish_with_a_backend_registered)
    response = _post(previewable)
    assert response.status_code == 500, response.text
    assert response.json()["detail"] == {"code": "preview_internal_error"}
    assert _only_preview(previewable.engine).payload is None


HOLD_CONTROL_ROW = (
    "SELECT workspace_id FROM scientific_workspace_control"
    " WHERE workspace_id = :workspace FOR UPDATE"
)


def test_admission_behind_a_held_workspace_control_row_is_a_retryable_busy_refusal(previewable):
    with Session(previewable.engine) as db:
        lock_workspace_control(db, DEVELOPMENT_SANDBOX_ID)
        db.commit()
    with _holding(previewable.engine, HOLD_CONTROL_ROW, workspace=DEVELOPMENT_SANDBOX_ID) as holder:
        response = _post(previewable)
        holder.commit()
    _assert_busy(response)
    assert [_rows(previewable.engine, model) for model in PREVIEW_ROWS] == [0, 0]


def test_preview_visibility_lock_wait_is_bounded(previewable):
    started = monotonic()
    with _holding(previewable.engine, "LOCK TABLE experiments IN ACCESS EXCLUSIVE MODE"):
        response = _post(previewable)
    _assert_busy(response)
    assert monotonic() - started < 5
    assert [_rows(previewable.engine, model) for model in PREVIEW_ROWS] == [0, 0]


def test_preview_poll_lock_wait_is_bounded(previewable, monkeypatch):
    lock = "LOCK TABLE jobs IN ACCESS EXCLUSIVE MODE"
    held = []
    with ExitStack() as stack:

        async def held_then_connected(_request):
            if not held:
                held.append(stack.enter_context(_holding(previewable.engine, lock)))
            return False

        monkeypatch.setattr(Request, "is_disconnected", held_then_connected)
        started = monotonic()
        response = _post(previewable)
    _assert_busy(response)
    assert monotonic() - started < 5


@contextmanager
def _request_commits():
    commits = []

    def count(connection):
        commits.append(connection)

    event.listen(request_engine, "commit", count)
    try:
        yield commits
    finally:
        event.remove(request_engine, "commit", count)


def test_each_preview_transaction_commits_once(
    previewable, monkeypatch, tmp_path, unanswered_budget
):
    with _request_commits() as commits:
        assert _post(previewable).status_code == 503
    assert len(commits) == 2
    monkeypatch.setattr(service, "_POLICY", FAMILY_POLICIES["preview"])
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    with _request_commits() as commits:
        assert _post(previewable).status_code == 200
    assert len(commits) == 2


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
