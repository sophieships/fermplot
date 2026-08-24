"""Compatibility re-export of the shipped synthetic-corpus loader.

The loader moved to :mod:`app.db.corpus.loader` so it ships in the production
image; :mod:`app.db.load_demo_corpus` is the operator command line. This module
keeps the ``scripts.synth_data.load_corpus`` import path working for local dev
tooling that predates the move.
"""

from app.db.corpus.loader import (
    CorpusLoadSummary,
    FaultHook,
    MetricCatalogNotReadyError,
    ProgressHook,
    load_corpus,
    read_manifest,
)

__all__ = [
    "CorpusLoadSummary",
    "FaultHook",
    "MetricCatalogNotReadyError",
    "ProgressHook",
    "load_corpus",
    "read_manifest",
]
