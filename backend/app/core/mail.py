"""Outbound email: the access-request notification, the invite link, and the reset link.

``EMAIL_BACKEND`` selects ``console`` (default: logged, never sent), ``ses`` (boto3,
default credential chain) or ``disabled``. ``send_email`` reports failure rather than
raising, so a recorded request never turns into a 500 because the mail hop failed.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import Protocol

from app.core.request_logging import json_logging_enabled
from app.db.database import SessionLocal
from app.models.domain import AuditAction, TargetType
from app.services.audit import log_event
from app.services.audit_context import AuditContext

logger = logging.getLogger(__name__)

BACKEND_ENV = "EMAIL_BACKEND"
FROM_ENV = "EMAIL_FROM"
NOTIFY_TO_ENV = "ACCESS_REQUEST_NOTIFY_TO"
PUBLIC_APP_URL_ENV = "PUBLIC_APP_URL"
REGION_ENVS = ("AWS_REGION", "AWS_DEFAULT_REGION")
CONFIGURATION_SET_ENV = "EMAIL_SES_CONFIGURATION_SET"

DEFAULT_BACKEND = "console"
DEFAULT_FROM = "fermPlot <noreply@fermplot.com>"
DEFAULT_NOTIFY_TO = "sophie@fermplot.com"
DEFAULT_PUBLIC_APP_URL = "https://alpha.fermplot.com"
DEFAULT_REGION = "us-east-1"
KNOWN_BACKENDS = frozenset({"console", "ses", "disabled"})


class _Sender(Protocol):
    def __call__(self, *, to: str, subject: str, text: str) -> bool: ...


def email_backend() -> str:
    """Return the configured backend name.

    Raises:
        RuntimeError: If ``EMAIL_BACKEND`` names an unknown backend. A typo must not
            fall back to "console" in production.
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
    """Return the SES configuration set sends are routed through, if one is named."""
    value = os.getenv(CONFIGURATION_SET_ENV, "").strip()
    return value or None


def _region() -> str:
    for name in REGION_ENVS:
        value = os.getenv(name)
        if value not in (None, ""):
            return value
    return DEFAULT_REGION


def _send_console(*, to: str, subject: str, text: str) -> bool:
    # INFO, not DEBUG: in development this log line is the inbox.
    if json_logging_enabled():
        logger.info("Email suppressed by the console backend")
    else:
        logger.info("Email (console backend, not sent) to=%s subject=%r\n%s", to, subject, text)
    return True


def _send_disabled(*, to: str, subject: str, text: str) -> bool:
    logger.debug("Email suppressed by the disabled backend")
    return True


def _send_ses(*, to: str, subject: str, text: str) -> bool:
    # Imported here so the console and disabled backends never import boto3.
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "sesv2",
        region_name=_region(),
        config=Config(connect_timeout=5, read_timeout=10, retries={"total_max_attempts": 1}),
    )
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


def send_email(
    *, to: str, subject: str, text: str, target_type: TargetType, target_id: str
) -> bool:
    """Send one plain-text message through the configured backend.

    Returns:
        ``True`` if the backend accepted the message, ``False`` if it raised. Never
        raises for a delivery failure: the record the caller made must stand either way.
    """
    # The backend lookup is inside the guard: this runs as a background task after the
    # response, so a fault raised here would surface nowhere.
    backend = os.getenv(BACKEND_ENV) or DEFAULT_BACKEND
    try:
        backend = email_backend()
        return _SENDERS[backend](to=to, subject=subject, text=text)
    except Exception as exc:  # noqa: BLE001 - every backend failure is reported the same way
        logger.exception("Email delivery failed (backend=%s)", backend)
        audit_db = SessionLocal()
        try:
            log_event(
                audit_db,
                ctx=AuditContext.system(),
                action=AuditAction.UPDATE,
                target_type=target_type,
                target_id=target_id,
                after={"notification": "failed", "backend": backend, "error": type(exc).__name__},
                strict=True,
            )
            audit_db.commit()
        finally:
            audit_db.close()
        return False


def _expiry_in_words(expires_at: datetime) -> str:
    moment = expires_at.astimezone(UTC)
    return f"on {moment.day} {moment:%B %Y} at {moment:%H:%M} UTC"


def access_request_notification(
    *,
    display_name: str,
    email: str,
    organization: str | None,
    reason: str | None,
    requested_at: datetime,
) -> tuple[str, str]:
    """Render the subject and body that tell an administrator about a request."""
    subject = f"[fermPlot] Access request from {display_name} <{email}>"
    lines = [
        "Someone asked for access to fermPlot.",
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
    subject = "You're approved for fermPlot"
    lines = [
        f"Hi {display_name},",
        "",
        "Your fermPlot access request was approved.",
        "",
        f"Set your password and sign in: {invite_url}",
        "",
        f"This link expires {_expiry_in_words(expires_at)}.",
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
    """Render the subject and body that carry a password-reset link to its recipient."""
    subject = "Reset your fermPlot password"
    lines = [
        f"Hi {display_name},",
        "",
        "Someone asked to reset the password for your fermPlot account.",
        "",
        f"Choose a new password: {reset_url}",
        "",
        f"This link expires {_expiry_in_words(expires_at)}.",
        "This link can be used once.",
        "",
        "If you did not ask for this, ignore this message; your password is unchanged.",
    ]
    return subject, "\n".join(lines) + "\n"


def reset_url_for(token: str) -> str:
    """Return the browser URL that completes a password reset."""
    return f"{public_app_url()}/reset-password?token={token}"
