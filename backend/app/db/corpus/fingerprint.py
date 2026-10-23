"""Canonical fingerprints over manifest entries, computed by both the generator and the loader."""

from __future__ import annotations

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.manifest import SyntheticRunManifest


def manifest_fingerprint_payload(manifest: SyntheticRunManifest) -> dict[str, object]:
    """Return the entry payload the corpus fingerprint covers, minus ``corpus_fingerprint``."""
    return manifest.model_dump(exclude={"corpus_fingerprint"})


def entry_fingerprint(manifest: SyntheticRunManifest) -> str:
    """Return the per-entry fingerprint, over everything but the two digests."""
    payload = manifest.model_dump(exclude={"corpus_fingerprint", "entry_fingerprint"})
    return canonical_digest(payload, ASCII_COMPACT)
