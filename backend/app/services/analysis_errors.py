"""Typed exceptions for analysis service failures."""


class AnalysisError(Exception):
    """Base class for analysis errors that map to HTTP responses."""


class AnalysisNotFoundError(AnalysisError):
    """Raised when an analysis input or artifact cannot be found."""

    def __init__(self, kind: str, identifier: str):
        super().__init__(f"{kind} {identifier} not found")


class AnalysisValidationError(AnalysisError):
    """Raised when an analysis request is semantically invalid."""
