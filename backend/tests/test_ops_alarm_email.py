"""The alarm email function renders plain-language emails and never drops one."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "alarm_email.py"


@pytest.fixture(scope="module")
def alarm_email():
    spec = importlib.util.spec_from_file_location("alarm_email", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _event(name, state, timestamp, previous_timestamp, description="An alarm", previous="OK"):
    return {
        "source": "aws.cloudwatch",
        "alarmData": {
            "alarmName": name,
            "state": {"value": state, "reason": "Threshold Crossed", "timestamp": timestamp},
            "previousState": {"value": previous, "timestamp": previous_timestamp},
            "configuration": {"description": description},
        },
    }


def test_a_missed_report_names_the_time_in_the_display_zone_and_what_to_check(alarm_email):
    subject, body = alarm_email.render(
        _event(
            "fermplot-stuck-states-missed",
            "ALARM",
            "2026-12-08T16:08:34.966+0000",
            "2026-11-16T10:18:55.928+0000",
        ),
        "America/Los_Angeles",
    )

    assert subject == "fermPlot alpha: the stuck-work check stopped reporting"
    assert "Since: Tue 8 Dec, 8:08 AM PST (16:08 UTC)" in body
    assert "df -h /" in body
    assert body.endswith("AWS reason: Threshold Crossed\n")


def test_a_recovery_states_how_long_the_check_was_down(alarm_email):
    subject, body = alarm_email.render(
        _event(
            "fermplot-stuck-states-missed",
            "OK",
            "2026-12-08T23:38:34.963+0000",
            "2026-12-08T16:08:34.966+0000",
            previous="ALARM",
        ),
        "America/Los_Angeles",
    )

    assert subject == "fermPlot alpha: the stuck-work check is reporting again"
    assert (
        "It stopped reporting at Tue 8 Dec, 8:08 AM PST (16:08 UTC) and recovered at "
        "Tue 8 Dec, 3:38 PM PST (23:38 UTC), after 7 h 30 min."
    ) in body


def test_an_error_alarm_gives_the_command_that_shows_the_error_lines(alarm_email):
    subject, body = alarm_email.render(
        _event(
            "fermplot-app-errors",
            "ALARM",
            "2026-12-09T06:10:00.000+0000",
            "2026-12-09T05:50:00.000+0000",
        ),
    )

    assert subject == "fermPlot alpha: the backend or the worker logged an error"
    assert "aws logs tail fermplot-alpha --region us-east-1 --since 30m" in body
    assert '($.level = "ERROR" && $.logger = "app.*")' in body
    assert "Runbook: docs/ops/deploy-production.md#logs." in body


def test_an_unknown_alarm_or_zone_still_renders(alarm_email):
    subject, body = alarm_email.render(
        _event(
            "fermplot-other",
            "ALARM",
            "2026-12-08T16:08:34.966+0000",
            "2026-12-08T15:00:00.000+0000",
            description="Something to look at {}",
        ),
        "Not/AZone",
    )

    assert subject == "fermPlot alarm: fermplot-other is ALARM"
    assert body.startswith("Something to look at {}\n\nSince: Tue 8 Dec, 16:08 UTC")


@pytest.fixture()
def published(monkeypatch):
    sent = []

    class _Client:
        def publish(self, **message):
            sent.append(message)

    monkeypatch.setitem(
        sys.modules, "boto3", types.SimpleNamespace(client=lambda service: _Client())
    )
    monkeypatch.setenv("TOPIC_ARN", "arn:aws:sns:us-east-1:000000000000:alarms")
    return sent


def test_an_event_that_cannot_be_rendered_is_published_raw(alarm_email, published):
    alarm_email.handler({"alarmData": {"alarmName": "fermplot-stuck-states"}}, None)

    assert published[0]["Subject"] == "fermPlot alarm: fermplot-stuck-states (unformatted)"
    assert '"alarmName": "fermplot-stuck-states"' in published[0]["Message"]


def test_an_ok_after_no_data_claims_no_outage(alarm_email):
    subject, body = alarm_email.render(
        _event(
            "fermplot-stuck-states",
            "OK",
            "2026-12-08T23:38:34.963+0000",
            "2026-12-08T23:30:00.000+0000",
            previous="INSUFFICIENT_DATA",
        ),
    )

    assert subject == "fermPlot alpha: nothing is stuck"
    assert "no data from Tue 8 Dec, 23:30 UTC until Tue 8 Dec, 23:38 UTC" in body
    assert "Work was stuck" not in body


def test_an_event_without_alarm_data_is_published_raw(alarm_email, published):
    alarm_email.handler({"alarmData": None}, None)

    assert published[0]["Subject"] == "fermPlot alarm: unknown alarm (unformatted)"


def test_a_subject_carries_no_line_break(alarm_email, published):
    alarm_email.handler(
        _event(
            "fermplot-api\u2028east",
            "ALARM",
            "2026-12-08T16:08:34.966+0000",
            "2026-12-08T15:00:00.000+0000",
        ),
        None,
    )

    assert published[0]["Subject"] == "fermPlot alarm: fermplot-api east is ALARM"
