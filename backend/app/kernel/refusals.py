"""Domain refusals that services raise and the API renders in one place."""

from collections.abc import Mapping
from enum import StrEnum

from app.kernel.wire import NO_STORE


class RefusalKind(StrEnum):
    """What a refusal means for its caller; each kind answers with one HTTP status."""

    INVALID = "invalid"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    BUSY = "busy"
    PRECONDITION_FAILED = "precondition_failed"
    TOO_LARGE = "too_large"
    PRECONDITION_REQUIRED = "precondition_required"
    RATE_LIMITED = "rate_limited"
    CLIENT_CLOSED = "client_closed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    DEADLINE_EXCEEDED = "deadline_exceeded"


_STATUS = {
    RefusalKind.INVALID: 422,
    RefusalKind.FORBIDDEN: 403,
    RefusalKind.NOT_FOUND: 404,
    RefusalKind.CONFLICT: 409,
    RefusalKind.BUSY: 409,
    RefusalKind.PRECONDITION_FAILED: 412,
    RefusalKind.TOO_LARGE: 413,
    RefusalKind.PRECONDITION_REQUIRED: 428,
    RefusalKind.RATE_LIMITED: 429,
    RefusalKind.CLIENT_CLOSED: 499,
    RefusalKind.FAILED: 500,
    RefusalKind.UNAVAILABLE: 503,
    RefusalKind.DEADLINE_EXCEEDED: 504,
}


class CodedError(Exception):
    """An input error with a stable machine code and the structured context that explains it."""

    code: str

    def __init__(
        self, message: str, *, code: str | None = None, context: Mapping[str, object] | None = None
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.context = dict(context or {})


class Refusal(Exception):
    """A request the domain refuses, with the detail and headers its response carries.

    A refusal with a code answers ``{"code": code, **fields}``; one without answers its
    ``text`` as a plain string. The exception's message is ``text``, else the ``message``
    field, the sentence a person reads beside the code, else the code.

    ``detail_fields`` carries context whose keys can include constructor argument names.
    """

    def __init__(
        self,
        kind: RefusalKind,
        code: str | None = None,
        *,
        text: str | None = None,
        headers: Mapping[str, str] | None = None,
        detail_fields: Mapping[str, object] | None = None,
        **fields: object,
    ) -> None:
        if detail_fields is not None:
            context = {key: value for key, value in detail_fields.items() if key != "code"}
            fields = {**context, **fields}
        said = text if text is not None else fields.get("message", code)
        super().__init__(said)
        self.kind = kind
        self.detail: object = text if code is None else {"code": code, **fields}
        self.headers = dict(headers or {})

    @property
    def status(self) -> int:
        """Return the HTTP status this refusal's kind answers with."""
        return _STATUS[self.kind]


class PreconditionRequiredError(Refusal):
    """A versioned edit arrived without ``If-Match``."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.PRECONDITION_REQUIRED, "precondition_required")


class PreconditionFailedError(Refusal):
    """``If-Match`` did not name the current record revision."""

    def __init__(self, *, current_record_revision: int, etag: str) -> None:
        super().__init__(
            RefusalKind.PRECONDITION_FAILED,
            "precondition_failed",
            text="stale precondition",
            current_record_revision=str(current_record_revision),
            etag=etag,
        )
        self.current_record_revision = current_record_revision
        self.etag = etag


class NotVisible(Refusal):
    """The object does not exist for this caller, so its existence is not revealed."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.NOT_FOUND, "not_found", headers=NO_STORE)


class BatchRefusal(Refusal):
    """A batch refused as a whole, with one JSON pointer and code per rejected item."""

    def __init__(
        self,
        code: str,
        errors: list[dict[str, str]],
        *,
        error_total: int,
        kind: RefusalKind = RefusalKind.INVALID,
    ) -> None:
        super().__init__(kind, code, errors=errors, error_total=error_total)
