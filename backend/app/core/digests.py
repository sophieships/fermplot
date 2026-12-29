"""Canonical JSON encoding and digest primitives for stored identities.

Every profile sorts object keys and keeps array order. The profiles differ only where a
stored digest already depends on the difference, so each family keeps its exact bytes;
new identities use ``ARTIFACT_V1``.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

if TYPE_CHECKING:
    from collections.abc import Buffer

_COMPACT = (",", ":")
_SPACED = (", ", ": ")


class CanonicalizationError(ValueError):
    """A value cannot be represented in the canonical artifact profile."""


def _artifact_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Enum):
        return _artifact_value(value.value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CanonicalizationError("Canonical artifact JSON carries finite numbers only")
        # -0.0 and 0.0 are the same quantity but serialize differently, so a payload
        # that only differs by the sign of a zero would otherwise get two hashes.
        if value == 0.0:
            return 0.0
        # Python writes a magnitude of 1e16 or more in exponent form; PostgreSQL parses
        # that literal into a numeric and hands the payload back in plain digits. Both
        # spell one quantity, so the plain digits are the canonical spelling and a stored
        # payload rehashes to the digest it was published under.
        text = repr(value)
        return int(Decimal(text)) if "e+" in text else value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise CanonicalizationError("Canonical artifact JSON carries finite numbers only")
        # Trailing zeros and the sign of a zero are scale, not quantity: 1.10, 1.1 and
        # 1.1E+0 are one number, and -0 is 0, so each must reach one set of bytes.
        normalized = value.normalize()
        return format(Decimal(0) if normalized == 0 else normalized, "f")
    if isinstance(value, (UUID, date, datetime)):
        return str(value)
    if isinstance(value, dict):
        normalized = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalizationError("Canonical artifact JSON uses string keys only")
            normalized[key] = _artifact_value(item)
        return normalized
    if isinstance(value, (list, tuple)):
        return [_artifact_value(item) for item in value]
    raise CanonicalizationError(f"Unsupported canonical artifact value: {type(value).__name__}")


def _readiness_evidence_value(value: object) -> object:
    if isinstance(value, float) and not math.isfinite(value):
        return {"float": str(value)}
    if isinstance(value, bytes):
        return {"bytes_sha256": sha256_hex(value), "length": len(value)}
    if isinstance(value, (UUID, datetime)):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _readiness_evidence_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_readiness_evidence_value(item) for item in value]
    return value


@dataclass(frozen=True)
class Profile:
    """One frozen JSON spelling: changing any field changes every digest stored under it.

    ``allow_nan`` False refuses NaN and infinities with ``ValueError``. ``fallback``
    encodes a value JSON has no type for; without one such a value is a ``TypeError``.
    ``normalize`` rewrites the whole value before encoding.
    """

    name: str
    ensure_ascii: bool
    separators: tuple[str, str]
    allow_nan: bool
    fallback: Callable[[Any], Any] | None = None
    normalize: Callable[[Any], Any] | None = None


ARTIFACT_V1 = Profile(
    "artifact-canonical-json-1",
    ensure_ascii=False,
    separators=_COMPACT,
    allow_nan=False,
    normalize=_artifact_value,
)
ASCII_COMPACT = Profile("ascii-compact", ensure_ascii=True, separators=_COMPACT, allow_nan=True)
ASCII_COMPACT_STR = Profile(
    "ascii-compact-str", ensure_ascii=True, separators=_COMPACT, allow_nan=True, fallback=str
)
ASCII_COMPACT_FINITE = Profile(
    "ascii-compact-finite", ensure_ascii=True, separators=_COMPACT, allow_nan=False
)
ASCII_COMPACT_FINITE_STR = Profile(
    "ascii-compact-finite-str",
    ensure_ascii=True,
    separators=_COMPACT,
    allow_nan=False,
    fallback=str,
)
ASCII_SPACED = Profile("ascii-spaced", ensure_ascii=True, separators=_SPACED, allow_nan=True)
UTF8_COMPACT = Profile("utf8-compact", ensure_ascii=False, separators=_COMPACT, allow_nan=True)


READINESS_EVIDENCE = Profile(
    "readiness-evidence",
    ensure_ascii=True,
    separators=_COMPACT,
    allow_nan=False,
    normalize=_readiness_evidence_value,
)


def canonical_bytes(value: Any, profile: Profile) -> bytes:
    """Return the UTF-8 encoding of ``value`` under ``profile``.

    Raises:
        CanonicalizationError: ``ARTIFACT_V1`` refused a non-finite number, a non-string
            key or an unsupported type.
        ValueError: A finite profile met NaN or an infinity.
        TypeError: A profile without a fallback met a value JSON has no type for.
    """
    if profile.normalize is not None:
        value = profile.normalize(value)
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=profile.ensure_ascii,
        allow_nan=profile.allow_nan,
        separators=profile.separators,
        default=profile.fallback,
    ).encode("utf-8")


def decimal_identity(value: str) -> list[int | str]:
    """Return an exact decimal identity shared by equivalent spellings."""
    number = Decimal(value)
    if number.is_zero():
        return [0, "0", 0]
    sign, digits, exponent = number.as_tuple()
    coefficient = "".join(str(digit) for digit in digits)
    shortened = coefficient.rstrip("0")
    return [sign, shortened, cast(int, exponent) + len(coefficient) - len(shortened)]


def canonical_digest(value: Any, profile: Profile) -> str:
    """Return the SHA-256 hex digest of ``value`` encoded under ``profile``."""
    return sha256_hex(canonical_bytes(value, profile))


def canonical_object(value: Any, profile: Profile) -> dict[str, object]:
    """Return ``value`` as the canonical JSON object a database column stores.

    Raises:
        CanonicalizationError: The encoded value is not a JSON object.
    """
    document = json.loads(canonical_bytes(value, profile))
    if not isinstance(document, dict):
        raise CanonicalizationError("A stored canonical document is an object")
    return document


def sha256_hex(data: bytes) -> str:
    """Return the SHA-256 hex digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def header_review_fingerprint(header: str) -> str:
    """Return the stable digest prefix stored with unnamed review codes."""
    return hashlib.sha1(header.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]


def short_fingerprint(data: bytes) -> str:
    """Return the first 16 hex characters of the SHA-256 of ``data``."""
    return sha256_hex(data)[:16]


def canonical_request_hash(
    *,
    path: Mapping[str, Any],
    body: Mapping[str, Any],
    precondition: str | None,
) -> str:
    """Return the SHA-256 of the canonical JSON form of a command's request."""
    request = {"path": dict(path), "body": dict(body), "precondition": precondition}
    return canonical_digest(request, ASCII_COMPACT_STR)


def signed_lock_key(data: bytes) -> int:
    """Return the PostgreSQL advisory lock key: the first 8 SHA-256 bytes as a signed bigint."""
    return int.from_bytes(bytes.fromhex(sha256_hex(data)[:16]), "big", signed=True)


class Sha256Stream:
    """A SHA-256 fed in chunks, for content too large to hold in memory."""

    def __init__(self) -> None:
        self._hash = hashlib.sha256()

    def update(self, chunk: Buffer) -> None:
        """Feed the next chunk."""
        self._hash.update(chunk)

    def hexdigest(self) -> str:
        """Return the hex digest of every chunk fed so far."""
        return self._hash.hexdigest()


def definition_digest(*, kind: str, title: str, spec: Any) -> str:
    """Hash the normalized definition: kind, title and complete specification."""
    return canonical_digest(
        {"profile": ARTIFACT_V1.name, "kind": kind, "title": title, "spec": spec}, ARTIFACT_V1
    )


def presentation_digest(*, kind: str, renderer_profile: str, presentation: Any) -> str:
    """Hash the frozen presentation the evidence was captured under."""
    return canonical_digest(
        {
            "profile": ARTIFACT_V1.name,
            "kind": kind,
            "renderer_profile": renderer_profile,
            "presentation": presentation,
        },
        ARTIFACT_V1,
    )


def payload_digest(payload: Any) -> str:
    """Hash the exact rendered evidence, including its frozen labels and warnings."""
    return canonical_digest({"profile": ARTIFACT_V1.name, "payload": payload}, ARTIFACT_V1)


def input_vector_digest(edges: Any) -> str:
    """Hash the ordered frozen input identities the evidence was produced from."""
    return canonical_digest({"profile": ARTIFACT_V1.name, "inputs": edges}, ARTIFACT_V1)


def dedup_key(
    *, definition_hash: str, input_vector_hash: str, presentation_hash: str, payload_hash: str
) -> str:
    """Return the semantic reuse identity: definition, inputs, presentation and content.

    This is deliberately not the transport idempotency key. Two different requests that
    mean the same evidence reuse one materialization; one request replayed after a lost
    response returns the same receipt. The payload hash is part of the key so that equal
    keys always mean equal content, whatever the input identities fail to cover.
    """
    return canonical_digest(
        {
            "profile": ARTIFACT_V1.name,
            "definition": definition_hash,
            "inputs": input_vector_hash,
            "presentation": presentation_hash,
            "payload": payload_hash,
        },
        ARTIFACT_V1,
    )
