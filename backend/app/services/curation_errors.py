"""Typed exceptions for curation service failures."""

from __future__ import annotations

from uuid import UUID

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
    """A validation error with a stable machine-readable ``code`` the worker copies onto the job.

    Test for this class, not a ``code`` attribute: every SQLAlchemy error also
    carries one (a documentation shortlink).
    """

    code = "curation_failed"


class CurationConflictError(CurationError):
    """Raised when a curation request conflicts with current state."""


class RemapMetricError(CurationError):
    """Raised when remap_metric records a failed action."""

    def __init__(self, message: str, action: CurationAction):
        super().__init__(message)
        self.action = action
        # The HTTP handler runs after the request session closes and expires the action.
        self.action_id = action.id
        self.action_type = action.action_type
        self.action_status = action.status


class SynchronousRemapError(CurationError):
    """An inline remap aborted before it could record a complete curation action."""

    def __init__(self, job_id: UUID):
        super().__init__("The remap failed and no changes were applied.")
        self.job_id = job_id
