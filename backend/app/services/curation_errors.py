"""Typed exceptions for curation service failures."""

from __future__ import annotations

from app.models.domain import CurationAction


class CurationError(Exception):
    """Base class for curation errors that map to HTTP responses."""


class CurationNotFoundError(CurationError):
    """Raised when a curation target cannot be found."""

    def __init__(self, kind: str, identifier: str):
        super().__init__(f"{kind} {identifier} not found")


class CurationValidationError(CurationError):
    """Raised when a curation request is semantically invalid."""


class CodedCurationError(CurationValidationError):
    """A validation error carrying a stable machine-readable code.

    The worker copies ``code`` onto the failed job's error detail, so an operator
    reading the job sees which refusal fired rather than only its prose. The
    failure snapshot tests for this class rather than for a ``code`` attribute:
    every SQLAlchemy error also carries one (a documentation shortlink).
    """

    code = "curation_failed"


class CurationConflictError(CurationError):
    """Raised when a curation request conflicts with current state."""


class RemapMetricError(CurationError):
    """Raised when remap_metric records a failed action."""

    def __init__(self, message: str, action: CurationAction):
        super().__init__(message)
        self.action = action
