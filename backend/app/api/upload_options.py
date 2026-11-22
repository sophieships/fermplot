"""The upload route's option form fields, parsed and refused before a file is stored."""

from typing import IO, Annotated, Any, NamedTuple
from uuid import UUID

from fastapi import Depends, Form, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.api import refusals
from app.core.ambr.options import plan_interpretation
from app.core.ambr.refusal import AmbrRefusal
from app.core.assay_reader_options import ReaderOptions
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.cedex_bio_ht import CedexBioHtOptions
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.refusal import (
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_PROFILE_INVALID,
    LayoutRefusal,
)
from app.core.nucleoview import NucleoViewOptions
from app.core.source_interpretation import SourceInterpretation
from app.core.vi_cell_xr import ViCellXrOptions
from app.db.database import get_db
from app.kernel.refusals import CodedError, Refusal, RefusalKind
from app.schemas.auth import Principal
from app.services.source_profiles import revision_layout, workspace_revision

AMBR_OPTIONS_MAX_BYTES = 64 * 1024
LAYOUT_PROFILE_MAX_BYTES = 512 * 1024
ASSAY_READER_MAX_BYTES = 64 * 1024
LAYOUT_CONFLICT = "upload_layout_conflict"
_TEXT: dict[str, object] = {"type": "string"}
_INTEGER: dict[str, object] = {"type": "integer"}
_EXTENSIONS: dict[str, object] = {"type": "array", "items": _TEXT}
LAYOUT_FIELD_REFUSALS = (
    refusals.coded_refusal(LAYOUT_PROFILE_INVALID, message=_TEXT, limit=_INTEGER),
    refusals.coded_refusal(
        LAYOUT_PROFILE_INVALID,
        message=_TEXT,
        problems={
            "type": "array",
            "items": {
                "type": "object",
                "required": ["loc", "message"],
                "properties": {"loc": _TEXT, "message": _TEXT},
            },
        },
        problem_count=_INTEGER,
    ),
)
LAYOUT_DOCUMENT_REFUSALS = (
    refusals.coded_refusal(LAYOUT_PROFILE_INVALID, message=_TEXT),
    *LAYOUT_FIELD_REFUSALS,
)
CONTAINER_MISMATCH = refusals.coded_refusal(
    LAYOUT_CONTAINER_MISMATCH, message=_TEXT, container=_TEXT, extensions=_EXTENSIONS
)
ASSAY_READER_REFUSALS = (
    refusals.coded_refusal("assay_reader_invalid", message=_TEXT, file_kind=_TEXT),
    refusals.coded_refusal("assay_reader_invalid", message=_TEXT, limit=_INTEGER),
    refusals.coded_refusal(
        "assay_reader_invalid", message=_TEXT, errors={"type": "array", "items": _TEXT}
    ),
)
_ASSAY_READERS = TypeAdapter(
    Annotated[
        CedexBioHtOptions | ViCellXrOptions | NucleoViewOptions, Field(discriminator="reader")
    ]
)


class AmbrInterval(BaseModel):
    """A half-open ``[start, end)`` window of naive times in the declared clock."""

    model_config = ConfigDict(extra="forbid")

    start: str
    end: str


class AmbrUploadOptions(BaseModel):
    """The ``ambr_options`` form field of an ambr250 station upload."""

    model_config = ConfigDict(extra="forbid")

    channels: list[str] | None = None
    interval: AmbrInterval | None = None


def coded_refusal(exc: CodedError) -> HTTPException:
    """Return the 422 that carries a coded refusal's code, message and context."""
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={**exc.context, "code": exc.code, "message": str(exc)},
    )


def parse_ambr_options(raw: str | None) -> AmbrUploadOptions:
    """Return the ``ambr_options`` field, or the defaults when it is absent.

    Raises:
        HTTPException: ``422 ambr_options_invalid`` when it is too long or does not validate.
    """
    if raw is None:
        return AmbrUploadOptions()
    if len(raw.encode("utf-8")) > AMBR_OPTIONS_MAX_BYTES:
        raise coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                f"ambr_options is longer than {AMBR_OPTIONS_MAX_BYTES} bytes",
            )
        )
    try:
        return AmbrUploadOptions.model_validate_json(raw)
    except ValidationError as exc:
        raise coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                "ambr_options must be a JSON object with optional channels (a list of "
                "VariableKeys) and interval ({start, end})",
                {"errors": [error["msg"] for error in exc.errors()]},
            )
        ) from exc


def parse_layout_profile(raw: str) -> LayoutProfile:
    """Return the profile the ``layout_profile`` field declares.

    Raises:
        HTTPException: ``422 layout_profile_invalid`` when it is too long or not grammar 1.
    """
    if len(raw.encode("utf-8")) > LAYOUT_PROFILE_MAX_BYTES:
        raise coded_refusal(
            LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                f"layout_profile is longer than {LAYOUT_PROFILE_MAX_BYTES} bytes",
                {"limit": LAYOUT_PROFILE_MAX_BYTES},
            )
        )
    try:
        return parse_profile(raw)
    except LayoutRefusal as exc:
        raise coded_refusal(exc) from exc


def parse_layout_document(document: dict[str, Any]) -> LayoutProfile:
    """Return the profile a JSON body's ``layout_profile`` object declares.

    Raises:
        HTTPException: ``422 layout_profile_invalid`` when it holds a lone surrogate, is
            too long or is not grammar 1.
    """
    try:
        raw = canonical_bytes(document, UTF8_COMPACT).decode()
    except UnicodeEncodeError as exc:
        raise coded_refusal(
            LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                "layout_profile holds a lone surrogate, which UTF-8 cannot encode",
                {},
            )
        ) from exc
    return parse_layout_profile(raw)


class UploadLayout(NamedTuple):
    """The layout an upload reads its file under, and the revision it came from."""

    profile: LayoutProfile | None
    revision_id: UUID | None


def upload_layout(
    layout_profile: str | None = Form(None),
    source_profile_revision_id: UUID | None = Form(None),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> UploadLayout:
    """Return the inline layout, or the layout of the revision the upload names.

    The revision is read in any state: the upload's command checks it after replaying a
    committed receipt, so a retry replays even once the revision cannot be read under.

    Raises:
        Refusal: ``422 upload_layout_conflict`` when the upload names both.
        HTTPException: ``422 layout_profile_invalid`` for an inline profile not grammar 1.
        NotVisible: No revision in the active workspace has this id.
    """
    if source_profile_revision_id is None:
        inline = None if layout_profile is None else parse_layout_profile(layout_profile)
        return UploadLayout(inline, None)
    if layout_profile is not None:
        raise Refusal(RefusalKind.INVALID, LAYOUT_CONFLICT)
    workspace_id = active_workspace(actor).id
    return UploadLayout(
        revision_layout(workspace_revision(db, workspace_id, source_profile_revision_id)),
        source_profile_revision_id,
    )


def _assay_reader_invalid(message: str, **context: object) -> HTTPException:
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={**context, "code": "assay_reader_invalid", "message": message},
    )


def parse_assay_reader(
    raw: str | None, file_kind: str, profile: LayoutProfile | None
) -> ReaderOptions | None:
    """Return the analyser reader the ``assay_reader`` field names, or None when it is absent.

    Raises:
        HTTPException: ``422 assay_reader_invalid`` when the field comes with another file
            kind or a layout profile, is too long, or does not validate.
    """
    if raw is None:
        return None
    if file_kind != "assay" or profile is not None:
        raise _assay_reader_invalid(
            "assay_reader applies only to file_kind 'assay' without a layout_profile",
            file_kind=file_kind,
        )
    if len(raw.encode("utf-8")) > ASSAY_READER_MAX_BYTES:
        raise _assay_reader_invalid(
            f"assay_reader is longer than {ASSAY_READER_MAX_BYTES} bytes",
            limit=ASSAY_READER_MAX_BYTES,
        )
    try:
        return _ASSAY_READERS.validate_json(raw)
    except ValidationError as exc:
        raise _assay_reader_invalid(
            'assay_reader must be {"reader": "cedex_bio_ht", "vi_cell_xr" or "nucleoview", '
            '"analytes": {test code or result key: metric code or null}}',
            errors=[error["msg"] for error in exc.errors()[:20]],
        ) from exc


def ambr_interpretation(
    package: IO[bytes], timezone: str | None, options: AmbrUploadOptions
) -> SourceInterpretation:
    """Return the interpretation of a station ZIP under the requested channels and interval.

    Raises:
        HTTPException: ``422`` with the ``ambr_*`` code of a refused package or option.
    """
    try:
        return plan_interpretation(
            package,
            timezone,
            options.channels,
            None if options.interval is None else (options.interval.start, options.interval.end),
        )
    except AmbrRefusal as exc:
        raise coded_refusal(exc) from exc
