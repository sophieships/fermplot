"""Refusals shared by artifact preparation services."""

from fastapi import HTTPException

from app.kernel.wire import NO_STORE


class ArtifactPreparationError(HTTPException):
    """One preparation refused for a reason the caller can act on."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(status, detail={"code": code}, headers=NO_STORE)
