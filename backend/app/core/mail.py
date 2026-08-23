"""Outbound email: the access-request notification, the invite link, and the reset link.

Three backends, chosen by ``EMAIL_BACKEND``: ``console`` (the default — the
message is logged, never sent, which is what development and the test suite
want), ``ses`` (Amazon SES through boto3, credentials from the default chain,
which on the deploy host is the instance profile), and ``disabled`` (silent
no-op). Sending is best effort by design: a request that was recorded must not
turn into a 500 because the mail hop failed, so ``send_email`` reports rather
than raises.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Protocol

logger = logging.getLogger(__name__)

BACKEND_ENV = "EMAIL_BACKEND"
FROM_ENV = "EMAIL_FROM"
NOTIFY_TO_ENV = "ACCESS_REQUEST_NOTIFY_TO"
PUBLIC_APP_URL_ENV = "PUBLIC_APP_URL"
REGION_ENVS = ("AWS_REGION", "AWS_DEFAULT_REGION")
CONFIGURATION_SET_ENV = "EMAIL_SES_CONFIGURATION_SET"

DEFAULT_BACKEND = "console"
DEFAULT_FROM = "FermPlot <noreply@fermplot.com>"
DEFAULT_NOTIFY_TO = "sophie@fermplot.com"
DEFAULT_PUBLIC_APP_URL = "https://beta.fermplot.com"
DEFAULT_REGION = "us-east-1"
KNOWN_BACKENDS = frozenset({"console", "ses", "disabled"})


class _Sender(Protocol):
    def __call__(self, *, to: str, subject: str, text: str) -> bool: ...


def email_backend() -> str:
    """Return the configured backend name.

    Raises:
        RuntimeError: If ``EMAIL_BACKEND`` names something this module cannot
            do. A typo must not silently fall back to "console" in production,
            where the symptom would be an administrator who never hears about
            a request.
    """
    value = (os.getenv(BACKEND_ENV) or DEFAULT_BACKEND).strip().lower()
    if value not in KNOWN_BACKENDS:
        raise RuntimeError(
            f"{BACKEND_ENV}={value!r} is not one of {', '.join(sorted(KNOWN_BACKENDS))}"
        )
    return value


def sender_address() -> str:
    """Return the From address outbound mail is sent as."""
    return os.getenv(FROM_ENV) or DEFAULT_FROM


def access_request_notify_to() -> str:
    """Return the address that hears about new access requests."""
    return os.getenv(NOTIFY_TO_ENV) or DEFAULT_NOTIFY_TO


def public_app_url() -> str:
    """Return the browser-facing origin links in mail are built on, no trailing slash."""
    return (os.getenv(PUBLIC_APP_URL_ENV) or DEFAULT_PUBLIC_APP_URL).rstrip("/")


def ses_configuration_set() -> str | None:
    """Return the SES configuration set sends are routed through, if one is named.

    The set is where bounce, complaint and reject events are published from, so
    a deployment that names it here keeps that reporting even if the sending
    identity's default set is ever cleared. ``None`` leaves the choice to SES
    (the identity's default, or no set at all).
    """
    value = os.getenv(CONFIGURATION_SET_ENV, "").strip()
    return value or None


def _region() -> str:
    for name in REGION_ENVS:
        value = os.getenv(name)
        if value:
            return value
    return DEFAULT_REGION


def _send_console(*, to: str, subject: str, text: str) -> bool:
    # INFO, not DEBUG: in development this log line *is* the inbox, and the
    # invite link inside it is how a developer finishes the flow locally.
    logger.info("Email (console backend, not sent) to=%s subject=%r\n%s", to, subject, text)
    return True


def _send_disabled(*, to: str, subject: str, text: str) -> bool:
    logger.debug("Email suppressed (EMAIL_BACKEND=disabled) to=%s subject=%r", to, subject)
    return True


def _send_ses(*, to: str, subject: str, text: str) -> bool:
    # Imported here so the console and disabled backends — and the unit suite —
    # never pay for, or depend on, boto3's import.
    import boto3

    client = boto3.client("sesv2", region_name=_region())
    request = {
        "FromEmailAddress": sender_address(),
        "Destination": {"ToAddresses": [to]},
        "Content": {
            "Simple": {
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {"Text": {"Data": text, "Charset": "UTF-8"}},
            }
        },
    }
    configuration_set = ses_configuration_set()
    if configuration_set is not None:
        request["ConfigurationSetName"] = configuration_set
    client.send_email(**request)
    return True


_SENDERS: dict[str, _Sender] = {
    "console": _send_console,
    "ses": _send_ses,
    "disabled": _send_disabled,
}


def send_email(*, to: str, subject: str, text: str) -> bool:
    """Send one plain-text message through the configured backend.

    Returns:
        ``True`` if the backend accepted the message, ``False`` if it raised.
        Never raises for a delivery failure: callers are recording something a
        person did (a sign-up, an approval) and the record must stand whether
        or not the notification got out. The failure is logged with the
        recipient and subject so an operator can resend by hand.
    """
    # The backend lookup sits inside the guard too: this runs as a background
    # task after the response has gone out, so a configuration fault raised
    # here would surface nowhere at all. Start-up validates the name so this
    # path is belt and braces, not the first line of defence.
    backend = os.getenv(BACKEND_ENV) or DEFAULT_BACKEND
    try:
        backend = email_backend()
        return _SENDERS[backend](to=to, subject=subject, text=text)
    except Exception:  # noqa: BLE001 - every backend failure is reported the same way
        logger.exception(
            "Email delivery failed (backend=%s) to=%s subject=%r", backend, to, subject
        )
        return False


def access_request_notification(
    *,
    display_name: str,
    email: str,
    organization: str | None,
    reason: str | None,
    requested_at: datetime,
) -> tuple[str, str]:
    """Render the subject and body that tell an administrator about a request."""
    subject = f"[FermPlot] Access request from {display_name} <{email}>"
    lines = [
        "Someone asked for access to FermPlot.",
        "",
        f"Name:         {display_name}",
        f"Email:        {email}",
        f"Organization: {organization or '—'}",
        f"Reason:       {reason or '—'}",
        f"Requested:    {requested_at.isoformat(timespec='seconds')}",
        "",
        f"Review: {public_app_url()}/admin/access-requests",
    ]
    return subject, "\n".join(lines) + "\n"


def invite_message(
    *,
    display_name: str,
    invite_url: str,
    expires_at: datetime,
) -> tuple[str, str]:
    """Render the subject and body that carry an invite link to its recipient."""
    subject = "You're approved for the FermPlot beta"
    lines = [
        f"Hi {display_name},",
        "",
        "Your FermPlot access request was approved.",
        "",
        f"Set your password and sign in: {invite_url}",
        "",
        f"This link expires {expires_at.isoformat(timespec='seconds')}.",
        "This link can be used once.",
    ]
    return subject, "\n".join(lines) + "\n"


def invite_url_for(token: str) -> str:
    """Return the browser URL that accepts an invite token."""
    return f"{public_app_url()}/invite/accept?token={token}"


def password_reset_message(
    *,
    display_name: str,
    reset_url: str,
    expires_at: datetime,
) -> tuple[str, str]:
    """Render the subject and body that carry a password-reset link to its recipient.

    Says plainly that an unrequested mail can be ignored: the link does nothing
    until it is used, and telling the person so is what keeps a stray request
    from reading as a breach.
    """
    subject = "Reset your FermPlot password"
    lines = [
        f"Hi {display_name},",
        "",
        "Someone asked to reset the password for your FermPlot account.",
        "",
        f"Choose a new password: {reset_url}",
        "",
        f"This link expires {expires_at.isoformat(timespec='seconds')}.",
        "This link can be used once.",
        "",
        "If you did not ask for this, ignore this message; your password is unchanged.",
    ]
    return subject, "\n".join(lines) + "\n"


def reset_url_for(token: str) -> str:
    """Return the browser URL that completes a password reset."""
    return f"{public_app_url()}/reset-password?token={token}"
