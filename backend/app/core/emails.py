"""One rule for the address an account is stored and matched under.

Sign-in looks an account up by exactly the form this produces, so the rule has
to be the same everywhere an address enters the system: the sign-in request, the
admin create request, and the bootstrap command.
"""

from __future__ import annotations

MAX_EMAIL_LENGTH = 255


def normalize_email(raw: str) -> str:
    """Fold an address to the single stored form, refusing what cannot be one.

    Args:
        raw: The submitted address.

    Returns:
        The trimmed, lower-cased address.

    Raises:
        ValueError: If the value cannot be an account address at all — empty,
            over length, lacking an ``@``, or carrying whitespace. Refusing
            these tells a sender nothing it does not already know about its own
            input, and it keeps an interior newline out of the sign-in log.
    """
    email = raw.strip().lower()
    if not email:
        raise ValueError("An email address is required")
    if len(email) > MAX_EMAIL_LENGTH:
        raise ValueError(f"An email address may be at most {MAX_EMAIL_LENGTH} characters")
    if "@" not in email or any(character.isspace() for character in email):
        raise ValueError("Not an email address")
    return email
