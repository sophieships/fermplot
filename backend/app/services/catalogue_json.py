"""Canonical JSON digests shared by catalogue snapshots and reviewed pilot plans."""

import hashlib
import json


def catalogue_digest(value: object) -> str:
    """Hash compact, sorted, ASCII JSON with finite numbers and string fallback values."""
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()
