"""Refusals shared by artifact preparation services."""

from fastapi import HTTPException

from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE


class ArtifactPreparationError(HTTPException):
    """One preparation refused for a reason the caller can act on."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(status, detail={"code": code}, headers=NO_STORE)


class CompareCaptureChanged(Refusal):
    """The displayed comparison can no longer be captured."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.CONFLICT, "compare_capture_inputs_changed", headers=NO_STORE)
