"""Golden bytes for every canonical JSON profile and the SHA-256 primitives."""

import hashlib
import math
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from app.core.digests import (
    ARTIFACT_V1,
    ASCII_COMPACT,
    ASCII_COMPACT_FINITE,
    ASCII_COMPACT_FINITE_STR,
    ASCII_COMPACT_STR,
    ASCII_SPACED,
    UTF8_COMPACT,
    CanonicalizationError,
    Sha256Stream,
    canonical_bytes,
    canonical_digest,
    canonical_object,
    canonical_sequence_digest,
    sha256_hex,
    short_fingerprint,
    signed_lock_key,
)

pytestmark = pytest.mark.core

IDENTITY = UUID("3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51")
WHEN = datetime(2026, 10, 22, 9, 30, tzinfo=UTC)
NESTED = {"b": [1, {"d": None, "c": True}], "a": "x"}

ALL = (
    ARTIFACT_V1, ASCII_COMPACT, ASCII_COMPACT_STR, ASCII_COMPACT_FINITE,
    ASCII_COMPACT_FINITE_STR, ASCII_SPACED, UTF8_COMPACT,
)
ASCII = (ASCII_COMPACT, ASCII_COMPACT_STR, ASCII_COMPACT_FINITE, ASCII_COMPACT_FINITE_STR)
WITHOUT_FALLBACK = (ASCII_COMPACT, ASCII_COMPACT_FINITE, ASCII_SPACED, UTF8_COMPACT)
WITH_STR_FALLBACK = (ASCII_COMPACT_STR, ASCII_COMPACT_FINITE_STR)


@pytest.mark.parametrize(
    ("profile", "expected"),
    [*((profile, b'"\\u00b5"') for profile in (*ASCII, ASCII_SPACED)),
     (ARTIFACT_V1, b'"\xc2\xb5"'), (UTF8_COMPACT, b'"\xc2\xb5"')],
)
def test_micro_sign_is_escaped_only_by_ascii_profiles(profile, expected):
    assert canonical_bytes("µ", profile) == expected


@pytest.mark.parametrize("profile", ALL)
def test_negative_zero_keeps_its_sign_outside_the_artifact_profile(profile):
    expected = b"0.0" if profile is ARTIFACT_V1 else b"-0.0"
    assert canonical_bytes(-0.0, profile) == expected


@pytest.mark.parametrize("profile", ALL)
def test_a_large_magnitude_is_plain_digits_only_in_the_artifact_profile(profile):
    expected = b"100000000000000000000" if profile is ARTIFACT_V1 else b"1e+20"
    assert canonical_bytes(1e20, profile) == expected


@pytest.mark.parametrize(
    ("value", "artifact", "as_string"),
    [
        (Decimal("1.20"), b'"1.2"', b'"1.20"'),
        (IDENTITY, b'"3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51"',
         b'"3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51"'),
        (WHEN, b'"2026-10-22 09:30:00+00:00"', b'"2026-10-22 09:30:00+00:00"'),
    ],
)
def test_values_without_a_json_type_need_a_fallback(value, artifact, as_string):
    assert canonical_bytes(value, ARTIFACT_V1) == artifact
    for profile in WITH_STR_FALLBACK:
        assert canonical_bytes(value, profile) == as_string
    for profile in WITHOUT_FALLBACK:
        with pytest.raises(TypeError):
            canonical_bytes(value, profile)


@pytest.mark.parametrize("profile", ALL)
def test_nesting_sorts_keys_and_keeps_array_order(profile):
    expected = (
        b'{"a": "x", "b": [1, {"c": true, "d": null}]}'
        if profile is ASCII_SPACED
        else b'{"a":"x","b":[1,{"c":true,"d":null}]}'
    )
    assert canonical_bytes(NESTED, profile) == expected


@pytest.mark.parametrize("profile", (ASCII_COMPACT, ASCII_COMPACT_STR, ASCII_SPACED, UTF8_COMPACT))
def test_nan_is_spelled_out_where_a_profile_allows_it(profile):
    assert canonical_bytes([math.nan], profile) == b"[NaN]"


@pytest.mark.parametrize("profile", (ASCII_COMPACT_FINITE, ASCII_COMPACT_FINITE_STR))
def test_finite_profiles_refuse_nan(profile):
    with pytest.raises(ValueError, match="Out of range float values"):
        canonical_bytes({"value": math.nan}, profile)


def test_the_artifact_profile_refuses_nan_and_foreign_keys():
    with pytest.raises(CanonicalizationError, match="finite numbers only"):
        canonical_bytes({"value": math.nan}, ARTIFACT_V1)
    with pytest.raises(CanonicalizationError, match="string keys only"):
        canonical_bytes({1: "x"}, ARTIFACT_V1)


def test_a_digest_is_the_sha256_of_the_profile_bytes():
    expected = hashlib.sha256(b'{"a":"x","b":[1,{"c":true,"d":null}]}').hexdigest()
    assert canonical_digest(NESTED, ASCII_COMPACT) == expected


@pytest.mark.parametrize(
    ("profile", "encoded"),
    [(ASCII_COMPACT, b'[{"a":"x","b":[1,{"c":true,"d":null}]},"\\u00b5"]'),
     (ASCII_SPACED, b'[{"a": "x", "b": [1, {"c": true, "d": null}]}, "\\u00b5"]')],
)
def test_a_sequence_digest_hashes_the_encoded_list(profile, encoded):
    expected = hashlib.sha256(encoded).hexdigest()
    assert canonical_sequence_digest(iter([NESTED, "µ"]), profile) == expected


def test_an_empty_sequence_digest_hashes_an_empty_list():
    expected = hashlib.sha256(b"[]").hexdigest()
    assert canonical_sequence_digest(iter([]), ASCII_COMPACT) == expected


def test_a_canonical_object_is_the_normalized_document():
    stored = canonical_object({"b": Decimal("1.10"), "a": -0.0, "µ": 1e20}, ARTIFACT_V1)
    assert stored == {"a": 0.0, "b": "1.1", "µ": 100000000000000000000}
    with pytest.raises(CanonicalizationError, match="is an object"):
        canonical_object([1], ARTIFACT_V1)


def test_sha256_primitives_agree():
    assert sha256_hex(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert short_fingerprint(b"") == "e3b0c44298fc1c14"
    assert signed_lock_key(b"") == 0xE3B0C44298FC1C14 - 2**64
    stream = Sha256Stream()
    for chunk in (b"fer", b"m", b"plot"):
        stream.update(chunk)
    assert stream.hexdigest() == hashlib.sha256(b"fermplot").hexdigest()
