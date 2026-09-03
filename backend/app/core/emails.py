"""One rule for the address an account is stored and matched under.

Sign-in looks an account up by exactly this form, so every entry point must use it.
"""

from __future__ import annotations

MAX_EMAIL_LENGTH = 255


def normalize_email(raw: str) -> str:
    """Fold an address to the single stored form: trimmed and lower-cased.

    Raises:
        ValueError: If the value is empty, over length, lacks an ``@``, or carries
            whitespace (which keeps an interior newline out of the sign-in log).
    """
    email = raw.strip().lower()
    if not email:
        raise ValueError("An email address is required")
    if len(email) > MAX_EMAIL_LENGTH:
        raise ValueError(f"An email address may be at most {MAX_EMAIL_LENGTH} characters")
    if "@" not in email or any(character.isspace() for character in email):
        raise ValueError("Not an email address")
    return email
