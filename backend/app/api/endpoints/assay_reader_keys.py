"""Listing the keys a staged analyser file holds under an assay reader, with no write."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import no_store_route
from app.api.endpoints import upload as upload_endpoint
from app.api.endpoints.source_file_preview import PAST_BOUND
from app.api.refusals import INTEGER, TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.cedex_bio_ht import (
    BIO_HT_FIELD_COUNT,
    BIO_HT_TITLE_INVALID,
    BIO_HT_VERSION_UNSUPPORTED,
    CedexBioHtReader,
)
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.nucleoview import NucleoViewReader
from app.core.parse_refusal_codes import CSV_PARSE_INVALID
from app.core.rate_limit import QUERY_LIMIT, limiter
from app.core.report_lines import REPORT_FORMAT_UNKNOWN, REPORT_LINE_INVALID
from app.core.vi_cell_xr import ViCellXrReader
from app.db.database import get_db
from app.kernel.refusals import NotVisible
from app.schemas.assay_reader_keys import AssayReaderKeyRead, AssayReaderKeys, AssayReaderName
from app.schemas.auth import Principal
from app.services.source_file_preview import admit_size
from app.services.staged_source_files import visible_staged_file

router = APIRouter(route_class=no_store_route("invalid_source_file_request"))

_READERS: dict[AssayReaderName, type[CedexBioHtReader | ViCellXrReader | NucleoViewReader]] = {
    "cedex_bio_ht": CedexBioHtReader,
    "vi_cell_xr": ViCellXrReader,
    "nucleoview": NucleoViewReader,
}
_TEXTS: dict[str, object] = {"type": "array", "items": TEXT}
_ROW: dict[str, dict[str, object]] = {"message": TEXT, "row": INTEGER, "row_index": INTEGER}
_CELL: dict[str, dict[str, object]] = {
    **_ROW,
    "column": TEXT,
    "column_position": INTEGER,
    "field": TEXT,
    "value": TEXT,
    "rule": TEXT,
}
FORMAT_REFUSALS = (
    coded_refusal(BIO_HT_TITLE_INVALID, **_CELL, expected=TEXT),
    coded_refusal(BIO_HT_VERSION_UNSUPPORTED, **_CELL, supported=_TEXTS),
    coded_refusal(BIO_HT_FIELD_COUNT, **_ROW, fields=INTEGER, expected=INTEGER),
    coded_refusal(REPORT_FORMAT_UNKNOWN, **_CELL),
    coded_refusal(REPORT_FORMAT_UNKNOWN, **_CELL, supported=_TEXTS),
    coded_refusal(REPORT_FORMAT_UNKNOWN, **_CELL, expected=TEXT),
    coded_refusal(REPORT_FORMAT_UNKNOWN, message=TEXT, key=TEXT, format=TEXT, rule=TEXT),
    coded_refusal(REPORT_LINE_INVALID, **_CELL),
    coded_refusal(CSV_PARSE_INVALID, message=TEXT, failure=TEXT, encoding=TEXT, offset=INTEGER),
    coded_refusal(CSV_PARSE_INVALID, **_ROW, failure=TEXT, column_position=INTEGER),
)


@router.get(
    "/source-files/{source_file_id}/assay-reader-keys",
    response_model=AssayReaderKeys,
    operation_id="list_source_file_assay_reader_keys",
    responses={
        **refusal_responses(
            404,
            "No staged source file in the active workspace has this id",
            coded_refusal("not_found"),
        ),
        **refusal_responses(413, "The file is over the preview's byte bound", PAST_BOUND),
        **validation_responses(coded_refusal("invalid_source_file_request"), *FORMAT_REFUSALS),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def list_assay_reader_keys(
    request: Request,
    source_file_id: UUID,
    reader: AssayReaderName = Query(...),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> AssayReaderKeys:
    """List each key the staged file holds that an upload with ``reader`` must map.

    A Cedex Bio HT export lists its distinct test codes with the unit of each code's
    first row; a Vi-CELL XR or NucleoView report lists its result lines with the unit
    the reader states for each. A file over the preview's byte bound is a 413, and a file
    not in the reader's format is a 422 with the reader's refusal.
    """
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    admit_size(row, "delimited")
    try:
        data = (upload_endpoint.UPLOAD_STORAGE_DIR / row.file_path).read_bytes()
    except FileNotFoundError as exc:
        raise NotVisible() from exc
    try:
        keys = _READERS[reader].keys(data)
    except LayoutRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc
    return AssayReaderKeys(
        id=row.id,
        reader=reader,
        keys=[AssayReaderKeyRead(key=key.key, unit=key.unit) for key in keys],
    )
