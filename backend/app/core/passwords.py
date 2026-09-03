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


def warm_password_hasher() -> None:
    """Precompute the dummy hash so the first unknown-account sign-in is not slower.

    ``_dummy_hash`` is lazy and only reached when no account matched, so without this
    the first unknown-email sign-in per process took twice as long: the enumeration
    signal the dummy verify exists to remove. Call before serving traffic.
    """
    _dummy_hash()


def hash_password(raw: str) -> str:
    """Hash a raw password with Argon2id.

    Raises:
        PasswordPolicyError: If the length is outside ``MIN_PASSWORD_LENGTH`` to
            ``MAX_PASSWORD_LENGTH``.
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
    """Verify a raw password against a stored hash; ``True`` only for a real, matching hash.

    Call this with ``stored=None`` when no account was found, instead of returning early:
    the dummy-hash verify keeps response timing from enumerating accounts.
    """
    if len(raw) > MAX_PASSWORD_LENGTH:
        # Reject before Argon2 runs: the work is attacker-controlled otherwise.
        logger.warning(
            "Rejected a %d-character password candidate above the %d-character maximum",
            len(raw),
            MAX_PASSWORD_LENGTH,
        )
        return False
    has_stored_hash = bool(stored)
    try:
        matched = _context.verify(raw, stored or _dummy_hash())
    except UnknownHashError:
        if has_stored_hash:
            # A stored value that is not an Argon2 hash is corrupt data, not a wrong password.
            logger.error("Stored password hash is unreadable; refusing verification")
        else:
            # Nothing was stored, so the unreadable hash is the dummy one: the backend is broken.
            logger.error("The Argon2 backend cannot verify its own dummy hash")
        return False
    # Not redundant: the dummy hash's plaintext is a literal in this file, so a
    # caller who submits it must still be refused when no real hash is stored.
    return matched and has_stored_hash


def needs_rehash(stored: str | None) -> bool:
    """Return whether a stored hash should be replaced on the next successful sign-in.

    ``True`` when the hash is missing, unreadable, or made with superseded parameters.
    """
    if not stored:
        return True
    try:
        return _context.needs_update(stored)
    except UnknownHashError:
        # Same as verify_password: a corrupt row must not take down a caller that sweeps
        # many accounts.
        logger.error("Stored password hash is unreadable; treating it as needing a rehash")
        return True
