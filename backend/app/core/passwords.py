"""Argon2 password hashing and verification for human sign-in."""

from __future__ import annotations

import logging
from functools import lru_cache

from passlib.context import CryptContext
from passlib.exc import UnknownHashError

logger = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024

_context = CryptContext(schemes=["argon2"], deprecated="auto")


class PasswordPolicyError(ValueError):
    """Raised when a raw password falls outside the accepted length bounds."""


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """Return a throwaway hash used to keep unknown-account verification costly."""
    return _context.hash("dummy-password-for-constant-work")


def hash_password(raw: str) -> str:
    """Hash a raw password with Argon2id.

    Args:
        raw: The plaintext password.

    Returns:
        The encoded Argon2 hash.

    Raises:
        PasswordPolicyError: If the password is shorter than
            ``MIN_PASSWORD_LENGTH`` or longer than ``MAX_PASSWORD_LENGTH``.
    """
    if len(raw) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
        )
    if len(raw) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Password must be at most {MAX_PASSWORD_LENGTH} characters"
        )
    return _context.hash(raw)


def verify_password(raw: str, stored: str | None) -> bool:
    """Verify a raw password against a stored hash.

    Callers must pass the same input for accounts that do not exist or carry no
    password: this verifies against a dummy hash instead of returning early, so
    response timing cannot enumerate accounts.

    Args:
        raw: The submitted plaintext password.
        stored: The encoded hash on the account, or ``None`` when there is none.

    Returns:
        ``True`` only when ``stored`` is a real hash that ``raw`` matches.
    """
    if len(raw) > MAX_PASSWORD_LENGTH:
        # Reject before Argon2 runs: the work is attacker-controlled otherwise.
        return False
    has_stored_hash = bool(stored)
    try:
        matched = _context.verify(raw, stored or _dummy_hash())
    except UnknownHashError:
        # A stored value that is not an Argon2 hash is corrupt data, not a
        # wrong password. Refuse the sign-in, but say so in the log.
        logger.error("Stored password hash is unreadable; refusing verification")
        return False
    return matched and has_stored_hash


def needs_rehash(stored: str | None) -> bool:
    """Return whether a stored hash should be replaced on the next successful sign-in.

    Args:
        stored: The encoded hash on the account, or ``None`` when there is none.

    Returns:
        ``True`` when the hash is missing or was made with superseded parameters.

    Raises:
        passlib.exc.UnknownHashError: If ``stored`` is not a recognisable hash.
    """
    if not stored:
        return True
    return _context.needs_update(stored)
