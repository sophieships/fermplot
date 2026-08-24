"""Canonical fingerprints over manifest entries.

The generator stamps these values into a manifest and the loader recomputes
them before it writes anything, so both sides must agree byte for byte. They
live here, in the shipped package, because only the loader half ships in the
production image.
"""

from __future__ import annotations

import hashlib
import json

from app.db.corpus.manifest import SyntheticRunManifest


def sha256_json(payload: object) -> str:
    """Return the SHA-256 of a payload serialized in one canonical JSON form."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def manifest_fingerprint_payload(manifest: SyntheticRunManifest) -> dict[str, object]:
    """Return the entry payload the corpus-level fingerprint is taken over.

    ``corpus_fingerprint`` is excluded because it is the value being derived.
    """
    return manifest.model_dump(exclude={"corpus_fingerprint"})


def entry_fingerprint(manifest: SyntheticRunManifest) -> str:
    """Return the per-entry fingerprint, over everything but the two digests."""
    payload = manifest.model_dump(exclude={"corpus_fingerprint", "entry_fingerprint"})
    return sha256_json(payload)
