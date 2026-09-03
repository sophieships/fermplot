"""Canonical fingerprints over manifest entries, computed by both the generator and the loader."""

from __future__ import annotations

import hashlib
import json

from app.db.corpus.manifest import SyntheticRunManifest


def sha256_json(payload: object) -> str:
    """Return the SHA-256 of a payload serialized in one canonical JSON form."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def manifest_fingerprint_payload(manifest: SyntheticRunManifest) -> dict[str, object]:
    """Return the entry payload the corpus fingerprint covers, minus ``corpus_fingerprint``."""
    return manifest.model_dump(exclude={"corpus_fingerprint"})


def entry_fingerprint(manifest: SyntheticRunManifest) -> str:
    """Return the per-entry fingerprint, over everything but the two digests."""
    payload = manifest.model_dump(exclude={"corpus_fingerprint", "entry_fingerprint"})
    return sha256_json(payload)
