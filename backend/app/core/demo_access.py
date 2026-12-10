"""Configuration for the read-only demo account."""

from __future__ import annotations

import os
from datetime import timedelta

from app.core.emails import normalize_email
from app.core.env import env_int

DEMO_USER_EMAIL_ENV = "DEMO_USER_EMAIL"
DEMO_SESSION_HOURS_ENV = "DEMO_SESSION_HOURS"
DEFAULT_DEMO_SESSION_HOURS = 4
DEMO_ROLE = "viewer"
DEMO_WORKSPACE_SLUG = "demo-lab"
DEMO_WORKSPACE_SLUG_ENV = "DEMO_WORKSPACE_SLUG"
PUBLIC_EXAMPLE_SLUG = "public-example"


def demo_workspace_slug() -> str:
    """Return the shared example workspace's slug: ``DEMO_WORKSPACE_SLUG`` or ``demo-lab``."""
    return (os.getenv(DEMO_WORKSPACE_SLUG_ENV) or "").strip() or DEMO_WORKSPACE_SLUG


class DemoNotConfiguredError(Exception):
    """``DEMO_USER_EMAIL`` is unset: this deployment offers no demo."""


class DemoAccountUnsafeError(Exception):
    """The configured demo account is missing or has authority outside the examples."""


def demo_configured() -> bool:
    """Return whether this deployment names a demo account at all."""
    return bool(os.getenv(DEMO_USER_EMAIL_ENV, "").strip())


def demo_user_email() -> str | None:
    """Return the configured demo address in stored form, or ``None`` when unset.

    Raises:
        DemoAccountUnsafeError: If the setting is not an email address.
    """
    if not demo_configured():
        return None
    try:
        return normalize_email(os.getenv(DEMO_USER_EMAIL_ENV, ""))
    except ValueError as exc:
        raise DemoAccountUnsafeError(f"{DEMO_USER_EMAIL_ENV} is unusable: {exc}") from None


def is_demo_address(email: str | None) -> bool:
    """Return whether ``email`` is the configured demo account's address."""
    if email is None:
        return False
    try:
        configured = demo_user_email()
    except DemoAccountUnsafeError:
        return False
    return configured is not None and configured == email


def demo_session_lifetime() -> timedelta:
    """Return how long a demo session may be refreshed after it started.

    Raises:
        RuntimeError: If ``DEMO_SESSION_HOURS`` is not a positive whole number.
    """
    return timedelta(
        hours=env_int(
            DEMO_SESSION_HOURS_ENV,
            default=DEFAULT_DEMO_SESSION_HOURS,
            minimum=0,
            blank="strip",
            invalid="must be a positive whole number",
            below_minimum="must be a positive whole number",
        )
    )
