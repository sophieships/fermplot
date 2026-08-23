"""Tests for Argon2 password hashing and verification."""

import pytest
from passlib.hash import argon2

from app.core import passwords
from app.core.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PasswordPolicyError,
    hash_password,
    needs_rehash,
    verify_password,
)

VALID_PASSWORD = "correct horse battery staple"


def test_hash_and_verify_round_trip():
    """Should verify a password against the hash it produced."""
    stored = hash_password(VALID_PASSWORD)

    # Argon2id specifically: passlib's default today, and what the module documents.
    assert stored.startswith("$argon2id$")
    assert stored != VALID_PASSWORD
    assert verify_password(VALID_PASSWORD, stored) is True


def test_hashes_are_salted_per_call():
    """Should never produce the same hash twice for the same password."""
    assert hash_password(VALID_PASSWORD) != hash_password(VALID_PASSWORD)


def test_wrong_password_fails():
    """Should reject a password that does not match the stored hash."""
    stored = hash_password(VALID_PASSWORD)

    assert verify_password("correct horse battery stapl3", stored) is False


@pytest.mark.parametrize("stored", [None, ""])
def test_missing_stored_hash_fails_without_raising(stored):
    """Should refuse sign-in for an account that carries no password hash."""
    assert verify_password(VALID_PASSWORD, stored) is False


def test_missing_stored_hash_still_runs_a_verification(monkeypatch: pytest.MonkeyPatch):
    """Should burn the same Argon2 work when no account hash exists.

    Asserts the dummy-verify branch is taken rather than comparing wall-clock
    durations, which are load-dependent and flaky (#485).
    """
    calls: list[tuple[str, str]] = []
    real_verify = passwords._context.verify

    def spy(raw, stored, **kwargs):
        calls.append((raw, stored))
        return real_verify(raw, stored, **kwargs)

    monkeypatch.setattr(passwords._context, "verify", spy)

    assert verify_password(VALID_PASSWORD, None) is False
    assert calls == [(VALID_PASSWORD, passwords._dummy_hash())]


def test_unreadable_stored_hash_fails_without_raising():
    """Should refuse sign-in when the stored value is not an Argon2 hash."""
    assert verify_password(VALID_PASSWORD, "not-a-hash") is False


def test_the_dummy_password_cannot_sign_into_a_passwordless_account():
    """The dummy hash's plaintext is public, so it must never authenticate anyone."""
    dummy_plaintext = "dummy-password-for-constant-work"

    assert passwords._context.verify(dummy_plaintext, passwords._dummy_hash()) is True
    assert verify_password(dummy_plaintext, None) is False
    assert verify_password(dummy_plaintext, "") is False


def test_password_below_the_minimum_is_refused():
    """Should reject a password shorter than the policy minimum at hashing time."""
    with pytest.raises(PasswordPolicyError, match=str(MIN_PASSWORD_LENGTH)):
        hash_password("a" * (MIN_PASSWORD_LENGTH - 1))


def test_password_above_the_maximum_is_refused():
    """Should reject an oversized password so Argon2 cost stays bounded."""
    with pytest.raises(PasswordPolicyError, match=str(MAX_PASSWORD_LENGTH)):
        hash_password("a" * (MAX_PASSWORD_LENGTH + 1))


def test_oversized_verification_fails_before_hashing(monkeypatch: pytest.MonkeyPatch):
    """Should reject an oversized candidate without running Argon2."""

    def fail(*args, **kwargs):
        raise AssertionError("Argon2 must not run for an oversized candidate")

    monkeypatch.setattr(passwords._context, "verify", fail)

    assert verify_password("a" * (MAX_PASSWORD_LENGTH + 1), hash_password(VALID_PASSWORD)) is False


def test_needs_rehash_detects_outdated_and_missing_hashes():
    """Should ask for a rehash for missing hashes and superseded parameters."""
    current = hash_password(VALID_PASSWORD)
    weaker = argon2.using(memory_cost=1024, time_cost=1).hash(VALID_PASSWORD)

    assert needs_rehash(current) is False
    assert needs_rehash(None) is True
    assert needs_rehash("") is True
    assert needs_rehash(weaker) is True
    assert needs_rehash("not-a-hash") is True


def test_warming_the_hasher_removes_the_first_unknown_account_penalty():
    """Should leave the dummy hash cached, so no sign-in pays to build it.

    The dummy verify is what makes an unknown email cost the same work as a
    known one. Computing it lazily meant the first unknown-email sign-in a
    worker handled was measurably slower — one clean enumeration sample per
    process.
    """
    from app.core.passwords import _dummy_hash, warm_password_hasher

    _dummy_hash.cache_clear()
    assert _dummy_hash.cache_info().currsize == 0

    warm_password_hasher()

    assert _dummy_hash.cache_info().currsize == 1
    misses_before = _dummy_hash.cache_info().misses
    verify_password("anything at all", None)
    assert _dummy_hash.cache_info().misses == misses_before
