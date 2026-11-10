"""Response and artifact job reports and heartbeat refusals."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app.workers import artifact_control, job_consumers
from app.workers.job_consumers import ARTIFACT_CONSUMER, RESPONSE_CONSUMER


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


def test_a_finished_response_attempt_heartbeat_reports_its_publication(sessions, monkeypatch):
    monkeypatch.setattr(job_consumers, "heartbeat_attempt", lambda *_: False)
    monkeypatch.setattr(job_consumers, "_refusal_reason", lambda *_: None)
    assert RESPONSE_CONSUMER.heartbeat(object(), SimpleNamespace(), 3) == job_consumers.PUBLISHED


def test_an_unrenewed_artifact_attempt_without_a_refusal_has_lost_its_lease(sessions, monkeypatch):
    monkeypatch.setattr(artifact_control, "heartbeat_attempt", lambda *_, **__: False)
    monkeypatch.setattr(artifact_control, "attempt_refused", lambda *_: None)
    assert ARTIFACT_CONSUMER.heartbeat(object(), SimpleNamespace(), 3) == "lease_expired"


def test_artifact_cancel_read_has_a_new_transaction_bound(monkeypatch):
    calls = []
    monkeypatch.setattr(job_consumers, "Session", lambda *_: nullcontext(object()))
    monkeypatch.setattr(artifact_control, "heartbeat_attempt", lambda *_, **__: calls.append("heartbeat") or True)
    monkeypatch.setattr(job_consumers, "bound_control_session", lambda *_: calls.append("bound"))
    monkeypatch.setattr(artifact_control, "attempt_refused", lambda *_: calls.append("refusal") or "cancelled")
    assert ARTIFACT_CONSUMER.heartbeat(object(), SimpleNamespace(), 3) == "cancelled"
    assert calls == ["heartbeat", "bound", "refusal"]
