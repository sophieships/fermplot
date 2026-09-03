"""Compatibility re-export of :mod:`app.db.corpus.loader` for local dev tooling."""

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
