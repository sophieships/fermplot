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
    stored = hash_password(VALID_PASSWORD)

    # Argon2id specifically: passlib's default today, and what the module documents.
    assert stored.startswith("$argon2id$")
    assert stored != VALID_PASSWORD
    assert verify_password(VALID_PASSWORD, stored) is True


def test_hashes_are_salted_per_call():
    assert hash_password(VALID_PASSWORD) != hash_password(VALID_PASSWORD)


def test_wrong_password_fails():
    stored = hash_password(VALID_PASSWORD)

    assert verify_password("correct horse battery stapl3", stored) is False


@pytest.mark.parametrize("stored", [None, ""])
def test_missing_stored_hash_fails_without_raising(stored):
    assert verify_password(VALID_PASSWORD, stored) is False


def test_missing_stored_hash_still_runs_a_verification(monkeypatch: pytest.MonkeyPatch):
    """Asserts the dummy-verify branch, not wall-clock durations, which are flaky (#485)."""
    calls: list[tuple[str, str]] = []
    real_verify = passwords._context.verify

    def spy(raw, stored, **kwargs):
        calls.append((raw, stored))
        return real_verify(raw, stored, **kwargs)

    monkeypatch.setattr(passwords._context, "verify", spy)

    assert verify_password(VALID_PASSWORD, None) is False
    assert calls == [(VALID_PASSWORD, passwords._dummy_hash())]


def test_unreadable_stored_hash_fails_without_raising():
    assert verify_password(VALID_PASSWORD, "not-a-hash") is False


def test_the_dummy_password_cannot_sign_into_a_passwordless_account():
    dummy_plaintext = "dummy-password-for-constant-work"

    assert passwords._context.verify(dummy_plaintext, passwords._dummy_hash()) is True
    assert verify_password(dummy_plaintext, None) is False
    assert verify_password(dummy_plaintext, "") is False


def test_password_below_the_minimum_is_refused():
    with pytest.raises(PasswordPolicyError, match=str(MIN_PASSWORD_LENGTH)):
        hash_password("a" * (MIN_PASSWORD_LENGTH - 1))


def test_password_above_the_maximum_is_refused():
    with pytest.raises(PasswordPolicyError, match=str(MAX_PASSWORD_LENGTH)):
        hash_password("a" * (MAX_PASSWORD_LENGTH + 1))


def test_oversized_verification_fails_before_hashing(monkeypatch: pytest.MonkeyPatch):

    def fail(*args, **kwargs):
        raise AssertionError("Argon2 must not run for an oversized candidate")

    monkeypatch.setattr(passwords._context, "verify", fail)

    assert verify_password("a" * (MAX_PASSWORD_LENGTH + 1), hash_password(VALID_PASSWORD)) is False


def test_needs_rehash_detects_outdated_and_missing_hashes():
    current = hash_password(VALID_PASSWORD)
    weaker = argon2.using(memory_cost=1024, time_cost=1).hash(VALID_PASSWORD)

    assert needs_rehash(current) is False
    assert needs_rehash(None) is True
    assert needs_rehash("") is True
    assert needs_rehash(weaker) is True
    assert needs_rehash("not-a-hash") is True


def test_warming_the_hasher_removes_the_first_unknown_account_penalty():
    from app.core.passwords import _dummy_hash, warm_password_hasher

    _dummy_hash.cache_clear()
    assert _dummy_hash.cache_info().currsize == 0

    warm_password_hasher()

    assert _dummy_hash.cache_info().currsize == 1
    misses_before = _dummy_hash.cache_info().misses
    verify_password("anything at all", None)
    assert _dummy_hash.cache_info().misses == misses_before
