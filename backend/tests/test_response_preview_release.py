"""Preview release: bounded waits, the original deadline, plan serialization and the clear."""

import threading
from contextlib import ExitStack
from time import sleep

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.endpoints import response_preview as endpoint
from app.core.clock import utc_now
from app.models.domain import MeasurementType
from app.schemas.response_preview import ResponsePreview
from app.services import response_preview as service
from tests.preview_fixtures import (
    HOLD_PREVIEW_ROWS,
    _assert_busy,
    _await_lock_waiter,
    _consume_on_first_poll,
    _holding,
    _on_first_poll,
    _only_preview,
    _post,
    claim_preview,
    publish_undecodable,
)
from tests.preview_fixtures import (
    previewable as previewable,
)
from tests.preview_fixtures import (
    unanswered_budget as unanswered_budget,
)
from tests.response_fixtures import _activate_plan
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

_HOLD_ACTIVE_PLAN = "SELECT id FROM active_pilot_catalogue_plan WHERE id = 1 FOR UPDATE"


def test_release_behind_a_held_preview_row_is_a_retryable_busy_refusal(
    previewable, monkeypatch, tmp_path
):
    with ExitStack() as stack:
        _consume_on_first_poll(
            monkeypatch,
            previewable,
            tmp_path,
            then=lambda: stack.enter_context(_holding(previewable.engine, HOLD_PREVIEW_ROWS)),
        )
        response = _post(previewable)
    _assert_busy(response)
    assert _only_preview(previewable.engine).payload is not None


def test_release_serializes_with_plan_activation(previewable, monkeypatch, tmp_path):
    activations = []
    locked_plan = service.active_plan

    def activate(rationale):
        _activate_plan(previewable.engine, previewable.catalogue, rationale=rationale)

    def plan_then_activate(db, *, lock=False):
        plan = locked_plan(db, lock=lock)
        if lock and not activations:
            activations.append(threading.Thread(target=activate, args=("Replanned",), daemon=True))
            activations[0].start()
            _await_lock_waiter(previewable.engine, "active_pilot_catalogue_plan")
        return plan

    monkeypatch.setattr(service, "active_plan", plan_then_activate)
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    delivered = _post(previewable)
    activations[0].join(10)
    assert delivered.status_code == 200, delivered.text

    _consume_on_first_poll(
        monkeypatch, previewable, tmp_path, then=lambda: activate("Replanned again")
    )
    replanned = _post(previewable)
    assert replanned.status_code == 409, replanned.text
    assert replanned.json()["detail"] == {"code": "preview_plan_changed"}
    with Session(previewable.engine) as db:
        assert (
            db.execute(
                text("SELECT count(*) FROM response_previews WHERE payload IS NOT NULL")
            ).scalar_one()
            == 0
        )


def test_release_withholds_a_payload_when_its_plan_becomes_stale(
    previewable, monkeypatch, tmp_path
):
    metric_id = previewable.catalogue["metric_id"]

    def change_approved_row():
        assert _only_preview(previewable.engine).payload is not None
        with Session(previewable.engine) as db, db.begin():
            db.get_one(MeasurementType, metric_id).description = "Revised after calculation"

    _consume_on_first_poll(monkeypatch, previewable, tmp_path, then=change_approved_row)
    response = _post(previewable)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": "pilot_plan_stale",
        "metric_code": "synthetic_titer",
        "changed_rows": [{"table": "measurement_types", "key": str(metric_id)}],
    }
    assert _only_preview(previewable.engine).payload is None


def test_release_cannot_deliver_after_the_original_deadline(
    previewable, monkeypatch, tmp_path, unanswered_budget
):
    with ExitStack() as stack:

        def hold_plan_across_the_deadline():
            left = (_only_preview(previewable.engine).deadline_at - utc_now()).total_seconds()
            sleep(max(left - 0.1, 0))
            holder = stack.enter_context(_holding(previewable.engine, _HOLD_ACTIVE_PLAN))
            timer = threading.Timer(0.18, holder.commit)
            stack.callback(timer.join)
            timer.start()

        _consume_on_first_poll(
            monkeypatch, previewable, tmp_path, then=hold_plan_across_the_deadline
        )
        response = _post(previewable)
    assert response.status_code in {503, 504}, response.text
    assert "snapshot" not in response.text


class _SlowDecode:
    @staticmethod
    def model_validate_json(data):
        sleep(0.5)
        return ResponsePreview.model_validate_json(data)


@pytest.mark.parametrize("timeout", ["plan_lock", "decode_budget"])
def test_release_timeouts_after_the_clear_roll_it_back(previewable, monkeypatch, tmp_path, timeout):
    with ExitStack() as stack:
        if timeout == "decode_budget":
            monkeypatch.setattr(endpoint, "TRANSACTION_MS", 300)
            monkeypatch.setattr(service, "ResponsePreview", _SlowDecode)
            then = None
        else:

            def then():
                stack.enter_context(_holding(previewable.engine, _HOLD_ACTIVE_PLAN))

        _consume_on_first_poll(monkeypatch, previewable, tmp_path, then=then)
        response = _post(previewable)
    _assert_busy(response)
    assert _only_preview(previewable.engine).payload is not None


def test_release_of_an_invalid_stored_payload_commits_the_clear(previewable, monkeypatch):
    _on_first_poll(
        monkeypatch,
        lambda: publish_undecodable(previewable.engine, claim_preview(previewable.engine)),
    )
    response = _post(previewable)
    assert response.status_code == 500, response.text
    assert response.json()["detail"] == {"code": "preview_internal_error"}
    assert _only_preview(previewable.engine).payload is None
