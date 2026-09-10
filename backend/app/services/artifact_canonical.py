"""One canonical JSON profile and the backend-owned hashes computed from it.

UTF-8, sorted object keys, stable array order, literal Unicode, finite numbers, a
normalized negative zero and plain digits for a magnitude PostgreSQL would not store in
exponent form. Every artifact hash is computed here from these bytes; a client never
hashes reserialized floats and calls the result scientific identity.
This profile is additive: it does not touch the retained-input digest profile or the
command receipt's own request hash.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

CANONICAL_PROFILE = "artifact-canonical-json-1"


class CanonicalizationError(ValueError):
    """A value cannot be represented in the canonical artifact profile."""


def _normalize(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Enum):
        return _normalize(value.value)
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
            normalized[key] = _normalize(item)
        return normalized
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    raise CanonicalizationError(f"Unsupported canonical artifact value: {type(value).__name__}")


def canonical_bytes(value: Any) -> bytes:
    """Return the canonical UTF-8 encoding of ``value``.

    Raises:
        CanonicalizationError: A non-finite number, non-string key or unsupported type.
    """
    return json.dumps(
        _normalize(value),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_digest(value: Any) -> str:
    """Return the SHA-256 of the canonical encoding of ``value``."""
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def canonical_object(value: Any) -> dict:
    """Return ``value`` as the canonical JSON object the database column stores."""
    document = json.loads(canonical_bytes(value))
    if not isinstance(document, dict):
        raise CanonicalizationError("A stored canonical artifact document is an object")
    return document


def definition_digest(*, kind: str, title: str, spec: Any) -> str:
    """Hash the normalized definition: kind, title and complete specification."""
    return canonical_digest(
        {"profile": CANONICAL_PROFILE, "kind": kind, "title": title, "spec": spec}
    )


def presentation_digest(*, kind: str, renderer_profile: str, presentation: Any) -> str:
    """Hash the frozen presentation the evidence was captured under."""
    return canonical_digest(
        {
            "profile": CANONICAL_PROFILE,
            "kind": kind,
            "renderer_profile": renderer_profile,
            "presentation": presentation,
        }
    )


def payload_digest(payload: Any) -> str:
    """Hash the exact rendered evidence, including its frozen labels and warnings."""
    return canonical_digest({"profile": CANONICAL_PROFILE, "payload": payload})


def input_vector_digest(edges: Any) -> str:
    """Hash the ordered frozen input identities the evidence was produced from."""
    return canonical_digest({"profile": CANONICAL_PROFILE, "inputs": edges})


def dedup_key(*, definition_hash: str, input_vector_hash: str, presentation_hash: str) -> str:
    """Return the semantic reuse identity: definition, inputs and frozen presentation.

    This is deliberately not the transport idempotency key. Two different requests that
    mean the same evidence reuse one materialization; one request replayed after a lost
    response returns the same receipt.
    """
    return canonical_digest(
        {
            "profile": CANONICAL_PROFILE,
            "definition": definition_hash,
            "inputs": input_vector_hash,
            "presentation": presentation_hash,
        }
    )
