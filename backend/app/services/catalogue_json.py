"""Canonical JSON digests shared by catalogue, command, spec and capability hashing."""

import hashlib
import json
from collections.abc import Callable, Iterable


def canonical_digest(value: object, *, compact: bool = True, allow_nan: bool = True,
                     default: Callable[[object], object] | None = None) -> str:
    """Return the SHA-256 of ``value`` rendered as sorted, ASCII JSON."""
    encoded = json.dumps(value, sort_keys=True, allow_nan=allow_nan, default=default,
                         separators=(",", ":") if compact else None)
    return hashlib.sha256(encoded.encode()).hexdigest()


def canonical_sequence_digest(items: Iterable[object]) -> str:
    """Return ``canonical_digest(list(items))`` while encoding one item at a time."""
    digest = hashlib.sha256(b"[")
    for index, item in enumerate(items):
        if index:
            digest.update(b",")
        digest.update(json.dumps(item, sort_keys=True, separators=(",", ":")).encode())
    digest.update(b"]")
    return digest.hexdigest()


def catalogue_digest(value: object) -> str:
    """Hash compact, sorted, ASCII JSON with finite numbers and string fallback values."""
    return canonical_digest(value, allow_nan=False, default=str)
