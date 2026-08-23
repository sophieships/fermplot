"""Tests for the outbound email backends."""

import logging
import sys
import types
from datetime import UTC, datetime

import pytest

from app.core import mail
from app.core.mail import (
    access_request_notification,
    email_backend,
    invite_message,
    invite_url_for,
    password_reset_message,
    public_app_url,
    reset_url_for,
    send_email,
)


def test_console_backend_logs_and_reports_success(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Should log the whole message at INFO and never hand it to a network."""
    monkeypatch.delenv("EMAIL_BACKEND", raising=False)
    caplog.set_level(logging.INFO, logger="app.core.mail")

    sent = send_email(to="person@example.com", subject="Hello", text="the body")

    assert sent is True
    assert email_backend() == "console"
    assert "person@example.com" in caplog.text
    assert "the body" in caplog.text


def test_disabled_backend_is_a_silent_success(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Should accept the message without logging it at INFO or above."""
    monkeypatch.setenv("EMAIL_BACKEND", "disabled")
    caplog.set_level(logging.INFO, logger="app.core.mail")

    assert send_email(to="person@example.com", subject="Hello", text="the body") is True
    assert "the body" not in caplog.text


def test_unknown_backend_is_refused(monkeypatch: pytest.MonkeyPatch):
    """Should raise rather than quietly fall back: a typo must not lose mail."""
    monkeypatch.setenv("EMAIL_BACKEND", "smtp")

    with pytest.raises(RuntimeError, match="EMAIL_BACKEND"):
        email_backend()


def test_send_with_an_unknown_backend_is_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Should log and return False from a background task, never raise out of it."""
    monkeypatch.setenv("EMAIL_BACKEND", "sess")
    caplog.set_level(logging.ERROR, logger="app.core.mail")

    assert send_email(to="person@example.com", subject="Hello", text="body") is False
    assert "backend=sess" in caplog.text


def test_application_startup_refuses_an_unknown_backend(monkeypatch: pytest.MonkeyPatch):
    """Should fail at start-up naming EMAIL_BACKEND, not on the first background send."""
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setenv("EMAIL_BACKEND", "sess")

    with pytest.raises(RuntimeError, match="EMAIL_BACKEND='sess'"):
        with TestClient(app):
            pass


def _install_fake_boto3(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> list[dict]:
    calls: list[dict] = []

    class _Client:
        def send_email(self, **kwargs):
            calls.append(kwargs)
            if fail:
                raise RuntimeError("MessageRejected")
            return {"MessageId": "abc"}

    fake = types.ModuleType("boto3")
    fake.client = lambda service, region_name=None: (  # type: ignore[attr-defined]
        calls.append({"_service": service, "_region": region_name}) or _Client()
    )
    monkeypatch.setitem(sys.modules, "boto3", fake)
    return calls


def test_ses_backend_sends_through_sesv2(monkeypatch: pytest.MonkeyPatch):
    """Should call sesv2.send_email with the configured From and region."""
    monkeypatch.setenv("EMAIL_BACKEND", "ses")
    monkeypatch.setenv("EMAIL_FROM", "FermPlot <noreply@fermplot.com>")
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    calls = _install_fake_boto3(monkeypatch)

    sent = send_email(to="person@example.com", subject="Subject", text="Body")

    assert sent is True
    assert calls[0] == {"_service": "sesv2", "_region": "eu-west-1"}
    request = calls[1]
    assert request["FromEmailAddress"] == "FermPlot <noreply@fermplot.com>"
    assert request["Destination"] == {"ToAddresses": ["person@example.com"]}
    assert request["Content"]["Simple"]["Subject"]["Data"] == "Subject"
    assert request["Content"]["Simple"]["Body"]["Text"]["Data"] == "Body"


def test_ses_backend_names_the_configuration_set_when_configured(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should route the send through EMAIL_SES_CONFIGURATION_SET, and omit it when unset."""
    monkeypatch.setenv("EMAIL_BACKEND", "ses")
    monkeypatch.delenv("EMAIL_SES_CONFIGURATION_SET", raising=False)
    calls = _install_fake_boto3(monkeypatch)
    send_email(to="person@example.com", subject="Subject", text="Body")
    assert "ConfigurationSetName" not in calls[1]

    monkeypatch.setenv("EMAIL_SES_CONFIGURATION_SET", " fermplot-beta ")
    calls = _install_fake_boto3(monkeypatch)
    send_email(to="person@example.com", subject="Subject", text="Body")
    assert calls[1]["ConfigurationSetName"] == "fermplot-beta"


def test_ses_failure_is_logged_and_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Should return False and log the recipient so an operator can resend by hand."""
    monkeypatch.setenv("EMAIL_BACKEND", "ses")
    _install_fake_boto3(monkeypatch, fail=True)
    caplog.set_level(logging.ERROR, logger="app.core.mail")

    sent = send_email(to="person@example.com", subject="Subject", text="Body")

    assert sent is False
    assert "person@example.com" in caplog.text
    assert "Email delivery failed" in caplog.text


def test_region_defaults_to_us_east_1(monkeypatch: pytest.MonkeyPatch):
    """Should pick the SES region from AWS_REGION, then AWS_DEFAULT_REGION, then us-east-1."""
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    assert mail._region() == "us-east-1"
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    assert mail._region() == "us-west-2"
    monkeypatch.setenv("AWS_REGION", "eu-central-1")
    assert mail._region() == "eu-central-1"


def test_public_app_url_drops_a_trailing_slash(monkeypatch: pytest.MonkeyPatch):
    """Should never produce a double slash in the links it builds."""
    monkeypatch.setenv("PUBLIC_APP_URL", "https://example.test/")
    assert public_app_url() == "https://example.test"
    assert invite_url_for("tok") == "https://example.test/invite/accept?token=tok"
    assert reset_url_for("tok") == "https://example.test/reset-password?token=tok"


def test_notification_names_the_requester_and_the_review_page(monkeypatch: pytest.MonkeyPatch):
    """Should put every field an administrator needs in the body."""
    monkeypatch.setenv("PUBLIC_APP_URL", "https://beta.example")

    subject, body = access_request_notification(
        display_name="Ada Lovelace",
        email="ada@example.com",
        organization="Analytical Engines",
        reason="Evaluating for our lab",
        requested_at=datetime(2026, 8, 23, 12, 0, tzinfo=UTC),
    )

    assert subject == "[FermPlot] Access request from Ada Lovelace <ada@example.com>"
    assert "Analytical Engines" in body
    assert "Evaluating for our lab" in body
    assert "https://beta.example/admin/access-requests" in body


def test_notification_renders_missing_optional_fields_as_a_dash():
    """Should not print 'None' for an organization or reason the requester skipped."""
    _subject, body = access_request_notification(
        display_name="Ada",
        email="ada@example.com",
        organization=None,
        reason=None,
        requested_at=datetime(2026, 8, 23, 12, 0, tzinfo=UTC),
    )

    assert "None" not in body
    assert "Organization: —" in body


def test_invite_message_carries_the_link_and_the_expiry():
    """Should tell the recipient where to go, how long they have, and that it is single-use."""
    subject, body = invite_message(
        display_name="Ada",
        invite_url="https://beta.example/invite/accept?token=abc",
        expires_at=datetime(2026, 8, 30, 12, 0, tzinfo=UTC),
    )

    assert subject == "You're approved for the FermPlot beta"
    assert "https://beta.example/invite/accept?token=abc" in body
    assert "2026-08-30" in body
    assert "used once" in body


def test_password_reset_message_carries_the_link_the_expiry_and_the_ignore_line():
    """Should name the link, the deadline, single use, and that an unasked-for mail is harmless."""
    subject, body = password_reset_message(
        display_name="Ada",
        reset_url="https://beta.example/reset-password?token=abc",
        expires_at=datetime(2026, 8, 30, 12, 0, tzinfo=UTC),
    )

    assert subject == "Reset your FermPlot password"
    assert "https://beta.example/reset-password?token=abc" in body
    assert "2026-08-30" in body
    assert "used once" in body
    assert "did not ask for this" in body
