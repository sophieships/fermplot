"""Typed exceptions for analysis service failures."""


class AnalysisError(Exception):
    """Base class for analysis errors that map to HTTP responses."""


class AnalysisValidationError(AnalysisError):
    """Raised when an analysis request is semantically invalid."""
