"""Compatibility re-export of the shipped workspace resolver.

``resolve_workspace`` moved to :mod:`app.db.corpus.workspace` so operator
commands can use it inside the production image.
"""

from app.db.corpus.workspace import resolve_workspace

__all__ = ["resolve_workspace"]
