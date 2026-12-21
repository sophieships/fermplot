"""Typed exceptions for curation service failures."""

from __future__ import annotations

from collections.abc import Mapping

from app.kernel.refusals import CodedError, Refusal, RefusalKind
from app.models.domain import CurationAction

INVALID_CURATION_REQUEST = "invalid_curation_request"


class CurationError(Refusal):
    """Base class for curation errors.

    A 422 without a code answers the class's ``code``, or ``invalid_curation_request``,
    with the message beside it. Every other status names its own code.
    """

    refusal_kind = RefusalKind.INVALID

    def __init__(
        self,
        message: str,
        code: str | None = None,
        /,
        *,
        headers: Mapping[str, str] | None = None,
        **fields: object,
    ) -> None:
        if code is None and self.refusal_kind is RefusalKind.INVALID:
            code = self.code if isinstance(self, CodedError) else INVALID_CURATION_REQUEST
            fields = {"message": message, **fields}
        super().__init__(
            self.refusal_kind, code, text=message, headers=headers, detail_fields=fields
        )


class CurationNotFoundError(CurationError):
    """Raised when a curation target cannot be found."""

    refusal_kind = RefusalKind.NOT_FOUND

    def __init__(self, kind: str, identifier: str) -> None:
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

    def __init__(
        self,
        message: str,
        code: str,
        /,
        *,
        headers: Mapping[str, str] | None = None,
        **fields: object,
    ) -> None:
        super().__init__(message, code, headers=headers, **{"message": message, **fields})


class RemapSupersededError(CurationConflictError):
    """A later mapping change prevents reversing this remap."""

    code = "curation_remap_superseded"

    def __init__(self, message: str) -> None:
        super().__init__(message, self.code)


class RemapMetricError(CurationError):
    """Raised when remap_metric records a failed action."""

    refusal_kind = RefusalKind.FAILED

    def __init__(self, message: str, action: CurationAction) -> None:
        super().__init__(
            message,
            f"{action.action_type}_reprocess_failed",
            message=message,
            curation_action_id=str(action.id),
            status=action.status,
        )
        self.action = action
