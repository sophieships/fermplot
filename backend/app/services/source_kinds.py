"""Shared refusal of reprocess on assay sources.

The time-series pipeline parses an assay file into an empty generation and then
supersedes the one that owns the samples and results (#644), so every entry
point refuses with one shared code.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from app.models.domain import DataSource, DataSourceKind
from app.services.curation_errors import CodedCurationError

ASSAY_REPROCESS_UNSUPPORTED = "assay_reprocess_unsupported"
ASSAY_REPROCESS_UNSUPPORTED_MESSAGE = (
    "Assay sources cannot be reprocessed yet. Re-upload the file to replace its "
    "results; reprocessing through the assay pipeline is tracked by #644."
)


class AssayReprocessUnsupportedError(CodedCurationError):
    """Raised when a queued reprocess job targets an assay source; the worker dead-letters it."""

    code = ASSAY_REPROCESS_UNSUPPORTED

    def __init__(self, data_source_id: str):
        super().__init__(f"{ASSAY_REPROCESS_UNSUPPORTED_MESSAGE} (data source {data_source_id})")
        self.data_source_id = data_source_id


def is_assay_source(data_source: DataSource | None) -> bool:
    """Return whether this data source's rows belong to the assay pipeline."""
    return data_source is not None and data_source.source_kind == DataSourceKind.ASSAY


def refuse_assay_reprocess(data_source: DataSource | None) -> None:
    """Refuse an HTTP reprocess request for an assay source.

    Raises:
        HTTPException: 409 with the shared code when the source is an assay source.
    """
    if not is_assay_source(data_source):
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": ASSAY_REPROCESS_UNSUPPORTED,
            "data_source_id": str(data_source.id),
            "message": ASSAY_REPROCESS_UNSUPPORTED_MESSAGE,
        },
    )
