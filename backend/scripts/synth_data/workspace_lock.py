"""Compatibility re-export of the shipped workspace corpus lock.

The lock moved to :mod:`app.db.corpus.workspace_lock` so it ships in the
production image. Local dev tooling still imports it from here.
"""

from app.db.corpus.workspace_lock import workspace_corpus_lock, workspace_lock_key

__all__ = ["workspace_corpus_lock", "workspace_lock_key"]
