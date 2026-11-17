"""Response job reports and heartbeat refusals."""

from contextlib import nullcontext
from functools import partial
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest

from app.workers import job_consumers
from app.workers.job_consumers import RESPONSE_CONSUMER
from app.workers.job_watch import run_watched


@pytest.fixture
def sessions(monkeypatch):
    monkeypatch.setattr(job_consumers, "Session", lambda *_: nullcontext(object()))
    monkeypatch.setattr(job_consumers, "bound_control_session", lambda *_: None)


@pytest.mark.parametrize("code,detail", [
    ("storage_refused", {"null\x00key": 1}),
    ("storage_refused", {"nested": ["null\x00value"]}),
    ("cap_not_applied", None),
    ("preparation_refused", {"unit": "g/L"}),
])
def test_response_reports_refuse_unstorable_text_and_undeclared_codes(code, detail):
    report = {"outcome": "failed", "code": code, "detail": detail}
    assert RESPONSE_CONSUMER.report_valid(report) is False


def test_response_details_preserve_unicode_and_literal_escape_text():
    report = {"outcome": "failed", "code": "storage_refused", "detail": {"unit": "µg", "text": r"\u0000"}}
    assert RESPONSE_CONSUMER.report_valid(report) is True


@pytest.mark.parametrize("report,valid", [
    ({"outcome": "published"}, False),
    ({"outcome": "published", "pointer_advanced": "true"}, False),
    ({"outcome": "published", "pointer_advanced": True}, True),
])
def test_a_published_report_is_valid_only_with_its_well_formed_publication(report, valid):
    assert RESPONSE_CONSUMER.report_valid(report) is valid


def test_a_finished_response_attempt_heartbeat_reports_its_publication(sessions, monkeypatch):
    monkeypatch.setattr(job_consumers, "heartbeat_attempt", lambda *_: False)
    monkeypatch.setattr(job_consumers, "_refusal_reason", lambda *_: None)
    assert RESPONSE_CONSUMER.heartbeat(object(), SimpleNamespace(), 3) == job_consumers.PUBLISHED


@pytest.mark.parametrize("renewed", [True, False])
def test_a_published_response_attempt_is_renewed_no_further(sessions, monkeypatch, renewed):
    heartbeats = []
    monkeypatch.setattr(
        job_consumers, "heartbeat_attempt", lambda *_: heartbeats.append(1) or renewed
    )
    monkeypatch.setattr(job_consumers, "_refusal_reason", lambda *_: None)

    result, refusal = run_watched(
        lambda stop: stop.wait(1),
        deadline=monotonic() + 60,
        heartbeat=partial(RESPONSE_CONSUMER.heartbeat, object(), SimpleNamespace(), 3),
        heartbeat_seconds=0,
        stopping=Event(),
        stopped_code="worker_stopped",
        stop_backend=lambda **_: None,
        exit_process=lambda code: None,
    )

    assert (result, refusal) == (False, None)
    if renewed:
        assert len(heartbeats) > 1
    else:
        assert heartbeats == [1]
