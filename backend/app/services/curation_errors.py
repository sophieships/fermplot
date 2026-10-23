"""Typed exceptions for curation service failures."""

from __future__ import annotations

from uuid import UUID

from app.kernel.refusals import CodedError, Refusal, RefusalKind
from app.models.domain import CurationAction


class CurationError(Refusal):
    """Base class for curation errors; without a code the response detail is the message."""

    refusal_kind = RefusalKind.INVALID

    def __init__(self, message: str, code: str | None = None, /, **fields: object) -> None:
        super().__init__(self.refusal_kind, code, text=message, **fields)


class CurationNotFoundError(CurationError):
    """Raised when a curation target cannot be found."""

    refusal_kind = RefusalKind.NOT_FOUND

    def __init__(self, kind: str, identifier: str):
        super().__init__(f"{kind} {identifier} not found", "not_found")


class CurationValidationError(CurationError):
    """Raised when a curation request is semantically invalid."""


class CodedCurationError(CurationValidationError, CodedError):
    """A validation error with a stable machine-readable ``code`` the worker copies onto the job.

    Test for this class, not a ``code`` attribute: every SQLAlchemy error also
    carries one (a documentation shortlink).
    """

    code = "curation_failed"


class CurationConflictError(CurationError):
    """Raised when a curation request conflicts with current state."""

    refusal_kind = RefusalKind.CONFLICT


class RemapMetricError(CurationError):
    """Raised when remap_metric records a failed action."""

    refusal_kind = RefusalKind.FAILED

    def __init__(self, message: str, action: CurationAction):
        super().__init__(
            message,
            f"{action.action_type}_reprocess_failed",
            message=message,
            curation_action_id=str(action.id),
            status=action.status,
        )
        self.action = action


class SynchronousRemapError(CurationError):
    """An inline remap aborted before it could record a complete curation action."""

    refusal_kind = RefusalKind.FAILED

    def __init__(self, job_id: UUID):
        message = "The remap failed and no changes were applied."
        super().__init__(
            message,
            "remap_metric_reprocess_failed",
            message=message,
            job_id=str(job_id),
            status="dead_letter",
        )
        self.job_id = job_id
