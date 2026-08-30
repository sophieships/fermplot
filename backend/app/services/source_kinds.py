"""What a data source's kind forbids.

Reprocess re-runs the time-series pipeline over a source's stored file. On an
assay source that pipeline recognizes no headers, parses zero rows, reports
success, and supersedes the generation that still owns the samples and assay
results — losing them from the product while every status says the job worked
(#644). Until reprocess can run the assay pipeline instead, every entry point
refuses an assay source with one shared code, so an API client, an operator, and
a queued job all get the same answer.

The refusal is a *stop*, not a fallback: re-uploading the file is the supported
way to replace an assay source's results today.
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
    """Raised when a queued reprocess job turns out to target an assay source.

    A validation error, so the worker classifies the job as a permanent failure
    and dead-letters it instead of retrying a refusal that cannot start passing.
    """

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
        HTTPException: 409 with the shared code when the source is an assay
            source; nothing at all for a time-series source.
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
