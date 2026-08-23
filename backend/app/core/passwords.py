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

    ``_dummy_hash`` is cached but computed lazily, and it is only reached when
    no account matched. That made the very first unknown-email sign-in a worker
    handled pay an extra Argon2 hash — roughly doubling its latency against a
    known-email request, which is the enumeration signal the dummy verify exists
    to remove. One sample per process, so call this before serving traffic.
    """
    _dummy_hash()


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

    Call this even when no account was found, passing ``stored=None``, instead of
    returning early: an unknown account verifies against a dummy hash, so
    response timing cannot enumerate accounts. The one path that does return
    early is an oversized candidate, which reveals only a length the sender
    already knows.

    Args:
        raw: The submitted plaintext password.
        stored: The encoded hash on the account, or ``None`` when there is none.

    Returns:
        ``True`` only when ``stored`` is a real hash that ``raw`` matches.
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
            # A stored value that is not an Argon2 hash is corrupt data, not a
            # wrong password. Refuse the sign-in, but say so in the log.
            logger.error("Stored password hash is unreadable; refusing verification")
        else:
            # Nothing was stored, so the unreadable hash is the dummy one: the
            # hashing backend itself is broken, not any account's data.
            logger.error("The Argon2 backend cannot verify its own dummy hash")
        return False
    # Not redundant: the dummy hash's plaintext is a literal in this file, so a
    # caller who submits it must still be refused when no real hash is stored.
    return matched and has_stored_hash


def needs_rehash(stored: str | None) -> bool:
    """Return whether a stored hash should be replaced on the next successful sign-in.

    Args:
        stored: The encoded hash on the account, or ``None`` when there is none.

    Returns:
        ``True`` when the hash is missing, unreadable, or was made with
        superseded parameters — every case that wants a fresh hash written.
    """
    if not stored:
        return True
    try:
        return _context.needs_update(stored)
    except UnknownHashError:
        # Match verify_password rather than raising: a hash nothing can read is
        # certainly one that should be replaced, and a corrupt row must not
        # take down a caller that sweeps many accounts.
        logger.error("Stored password hash is unreadable; treating it as needing a rehash")
        return True
