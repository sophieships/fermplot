"""The upload route's option form fields, parsed and refused before a file is stored."""

from dataclasses import dataclass
from typing import IO, Annotated, Any, NamedTuple, get_args
from uuid import UUID

from fastapi import Depends, Form
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    Json,
    TypeAdapter,
    ValidationError,
)
from pydantic_core import CoreSchema, core_schema
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import refusals
from app.api.refusals import INTEGER, TEXT
from app.auth import active_workspace, require_workspace_technician
from app.core.ambr.options import plan_interpretation
from app.core.ambr.refusal import AmbrRefusal
from app.core.assay_reader_options import ReaderOptions
from app.core.cedex_bio_ht import CedexBioHtOptions
from app.core.clock import utc_now
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile import (
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_PROFILE_INVALID,
    LayoutProfile,
    LayoutRefusal,
    RecordingClock,
    Sheet,
    answer,
    list_series,
    parse_profile,
    propose_sheet,
    read_sheet,
    row_questions,
)
from app.core.nucleoview import NucleoViewOptions
from app.core.source_interpretation import SourceInterpretation, current_interpretation
from app.core.strict_timestamp import TimestampParseError, parse_timestamp
from app.core.vi_cell_xr import ViCellXrOptions
from app.db.database import get_db
from app.kernel.refusals import CodedError, Refusal, RefusalKind
from app.models.domain import SourcePreviewJob
from app.schemas.auth import Principal
from app.schemas.source_files import SourceFilePreview, SpecifiedSchemaUpload
from app.services.assay_csv_header import TIME_COLUMNS, header_has_assay_columns
from app.services.channel_rules import revision_rules
from app.services.source_preview_jobs import preview_request, verified_result
from app.services.source_profile_tables import revision_layout
from app.services.source_profiles import workspace_revision
from app.services.staged_source_files import StagedBytes, visible_staged_file

AMBR_OPTIONS_MAX_BYTES = 64 * 1024
LAYOUT_PROFILE_MAX_BYTES = 512 * 1024
ASSAY_READER_MAX_BYTES = 64 * 1024
LAYOUT_CONFLICT = "upload_layout_conflict"
_TEXTS: dict[str, object] = {"type": "array", "items": TEXT}
LAYOUT_FIELD_REFUSALS = (
    refusals.coded_refusal(LAYOUT_PROFILE_INVALID, message=TEXT, limit=INTEGER),
    refusals.coded_refusal(
        LAYOUT_PROFILE_INVALID,
        message=TEXT,
        problems={
            "type": "array",
            "items": {
                "type": "object",
                "required": ["loc", "message"],
                "properties": {"loc": TEXT, "message": TEXT},
            },
        },
        problem_count=INTEGER,
    ),
)
LAYOUT_DOCUMENT_REFUSALS = (
    refusals.coded_refusal(LAYOUT_PROFILE_INVALID, message=TEXT),
    *LAYOUT_FIELD_REFUSALS,
)
CONTAINER_MISMATCH = refusals.coded_refusal(
    LAYOUT_CONTAINER_MISMATCH, message=TEXT, container=TEXT, extensions=_TEXTS
)
ASSAY_READER_REFUSALS = (
    refusals.coded_refusal("assay_reader_invalid", message=TEXT, file_kind=TEXT),
    refusals.coded_refusal("assay_reader_invalid", message=TEXT, limit=INTEGER),
    refusals.coded_refusal("assay_reader_invalid", message=TEXT, errors=_TEXTS),
    refusals.coded_refusal("assay_reader_extension_unsupported", message=TEXT),
)
_REFUSED_CHANNELS: dict[str, object] = {
    "type": "array",
    "items": {
        "type": "object",
        "required": ["variable_key", "code"],
        "properties": {"variable_key": TEXT, "code": TEXT},
    },
}
_CHANNEL_CODES = (
    "ambr_channel_definition_conflict",
    "ambr_channel_not_in_catalog",
    "ambr_channel_property",
    "ambr_channel_setpoint",
    "ambr_channel_not_present_value",
    "ambr_channel_text_payload",
    "ambr_channel_not_numeric",
    "ambr_channel_extend_points_forward",
    "ambr_channel_mode_unsupported",
    "ambr_channel_unitless",
    "ambr_channel_not_in_package",
)
_MEMBER_CODES = (
    "ambr_zip_member_path_invalid",
    "ambr_zip_member_symlink",
    "ambr_zip_member_encrypted",
    "ambr_zip_member_duplicate",
)
STATION_PACKAGE_REFUSALS = (
    refusals.coded_refusal("ambr_required_member_missing", message=TEXT, basename=TEXT),
    refusals.coded_refusal(
        "ambr_required_member_duplicate", message=TEXT, basename=TEXT, members=_TEXTS
    ),
    *(refusals.coded_refusal(code, message=TEXT, member=TEXT) for code in _MEMBER_CODES),
    refusals.coded_refusal("ambr_zip_invalid", message=TEXT),
    refusals.coded_refusal("ambr_zip_invalid", message=TEXT, member=TEXT),
    refusals.coded_refusal(
        "ambr_zip_too_many_members", message=TEXT, members=INTEGER, limit=INTEGER
    ),
    refusals.coded_refusal(
        "ambr_zip_too_large", message=TEXT, expanded_bytes=INTEGER, limit=INTEGER
    ),
    refusals.coded_refusal("ambr_zip_too_large", message=TEXT, member=TEXT, limit=INTEGER),
    refusals.coded_refusal(
        "ambr_station_mismatch",
        message=TEXT,
        stations={"type": "object", "additionalProperties": _TEXTS},
    ),
    refusals.coded_refusal("ambr_catalog_format_unsupported", message=TEXT, header=TEXT),
    refusals.coded_refusal("ambr_catalog_invalid", message=TEXT),
    refusals.coded_refusal(
        "ambr_experiment_format_unsupported", message=TEXT, member=TEXT, header=TEXT
    ),
    refusals.coded_refusal(
        "ambr_history_format_unsupported", message=TEXT, member=TEXT, header=_TEXTS
    ),
    refusals.coded_refusal("ambr_history_invalid", message=TEXT, member=TEXT, offset=INTEGER),
    refusals.coded_refusal(
        "ambr_record_invalid", message=TEXT, member=TEXT, line_number=INTEGER, limit=INTEGER
    ),
)
STATION_REFUSALS = (
    refusals.coded_refusal("upload_timezone_invalid", message=TEXT),
    refusals.coded_refusal("ambr_timezone_required", message=TEXT),
    refusals.coded_refusal("ambr_zip_extension_unsupported", message=TEXT),
    refusals.coded_refusal("ambr_options_invalid", message=TEXT),
    refusals.coded_refusal("ambr_options_invalid", message=TEXT, errors=_TEXTS),
    *(
        refusals.coded_refusal(code, message=TEXT, refused_channels=_REFUSED_CHANNELS)
        for code in _CHANNEL_CODES
    ),
    refusals.coded_refusal("ambr_no_channels", message=TEXT),
    refusals.coded_refusal("ambr_no_channels", message=TEXT, refused_channels=_REFUSED_CHANNELS),
    refusals.coded_refusal("ambr_channel_duplicate", message=TEXT, duplicates=_TEXTS),
    refusals.coded_refusal("ambr_interval_invalid", message=TEXT, start=TEXT, end=TEXT),
    *STATION_PACKAGE_REFUSALS,
)
_ReaderOptions = CedexBioHtOptions | ViCellXrOptions | NucleoViewOptions
AssayReader = Annotated[_ReaderOptions, Field(discriminator="reader")]
_ASSAY_READERS = TypeAdapter(AssayReader)


@dataclass(frozen=True)
class JsonText:
    """Declare a form field's text as a JSON document that ``content`` describes."""

    content: Any

    def __get_pydantic_core_schema__(
        self, source: type[Any], handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        """Validate the field as text, and describe it with the schema of its JSON."""
        # FastAPI validates form fields in Python mode, so only the schema reads the JSON branch.
        return core_schema.json_or_python_schema(
            json_schema=handler.generate_schema(Json[self.content]),
            python_schema=handler(source),
        )


class AssayReaderFormat(BaseModel):
    """An analyser reader the ``assay_reader`` field can name, and the extensions it reads."""

    reader: str
    extensions: list[str]


class UploadLimits(BaseModel):
    """What the upload route will accept, for the form that has to say so up front.

    Filled from the route's own constants: a hint that drifts from the check is worse
    than none.
    """

    max_file_size_bytes: int = Field(..., ge=1)
    accepted_extensions: list[str]
    accepted_media_types: list[str]
    layout_profile_extensions: list[str]
    specified_schema_extensions: list[str]
    layout_profile_media_types: list[str]
    layout_profile_max_bytes: int = Field(..., ge=1)
    station_extensions: list[str]
    assay_readers: list[AssayReaderFormat]
    reactor_terms: list[str] = Field(default_factory=list)


def assay_reader_formats() -> list[AssayReaderFormat]:
    """Return each analyser reader's name and extensions, as its options class declares them."""
    return [
        AssayReaderFormat(
            reader=get_args(options.model_fields["reader"].annotation)[0],
            extensions=list(options.extensions),
        )
        for options in get_args(_ReaderOptions)
    ]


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


AmbrOptionsField = Annotated[str, JsonText(AmbrUploadOptions)] | None
SpecifiedSchemaField = Annotated[str, JsonText(SpecifiedSchemaUpload)] | None
AssayReaderField = Annotated[str, JsonText(AssayReader)] | None


def coded_refusal(exc: CodedError) -> Refusal:
    """Return the 422 that carries a coded refusal's code, message and context."""
    return Refusal(RefusalKind.INVALID, exc.code, message=str(exc), detail_fields=exc.context)


def parse_ambr_options(raw: str | None) -> AmbrUploadOptions:
    """Return the ``ambr_options`` field, or the defaults when it is absent.

    Raises:
        Refusal: ``422 ambr_options_invalid`` when it is too long or does not validate.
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
        Refusal: ``422 layout_profile_invalid`` when it is too long or not grammar 1.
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
        Refusal: ``422 layout_profile_invalid`` when it holds a lone surrogate, is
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


QUESTIONS = {"clock_review_required", "clock_reset_repeated", "sample_results_conflict"}


def _check_plain_assay(sheet: Sheet, names: list[str], timezone: str | None) -> None:
    # The plain assay reader has exactly one value column, even for numeric repeat labels.
    # Either time field may be blank when a file supplies both.
    for p, name in enumerate(names):
        if name in TIME_COLUMNS and any(row_questions(sheet, [p], [names.index("value")])):
            raise LayoutRefusal(
                "sample_results_conflict", "Choose which sample result to keep.", {}
            )
    if "sample_timestamp" not in names:
        return
    column = names.index("sample_timestamp")
    profile = current_interpretation("assay", timezone)
    clock = RecordingClock(b"", None, utc_now())
    for index, cells in sheet.all_rows():
        if not (raw := cells[column].strip()):
            continue
        try:
            stamp = parse_timestamp(raw, profile, row_number=index + 1, column_name=names[column])
        except TimestampParseError:
            continue
        clock.place(stamp, index + 1, column)


def check_questions(data: bytes, profile: LayoutProfile | None, timezone: str | None) -> None:
    """Check only complete delimited samples available from the checksum pass."""
    if not data or data.startswith(b"PK") or (profile and profile.container.kind != "delimited"):
        return
    try:
        if profile is None:
            sheet = read_sheet(data)
            names = [name.strip().casefold() for name in sheet.header]
            if header_has_assay_columns(names):
                _check_plain_assay(sheet, names, timezone)
                return
            proposal = propose_sheet(sheet)
            if any(q.kind == "sample_result" for q in proposal.questions):
                raise LayoutRefusal(
                    "sample_results_conflict", "Choose which sample result to keep.", {}
                )
            profile = answer(proposal, {})
        list_series(data, profile, uploaded_at=utc_now(), timezone=timezone)
    except LayoutRefusal as exc:
        if exc.code in QUESTIONS:
            raise coded_refusal(exc) from exc


def check_review(
    db: Session,
    actor: Principal,
    source: StagedBytes | None,
    layout: UploadLayout,
    timezone: str | None,
) -> bool:
    if not source or not layout.profile or source.reservation_id is None:
        return False
    workspace = active_workspace(actor).id
    if (
        db.scalar(
            select(SourcePreviewJob.id)
            .where(
                SourcePreviewJob.source_file_id == source.id,
                SourcePreviewJob.workspace_id == workspace,
            )
            .limit(1)
        )
        is None
    ):
        return False
    row = visible_staged_file(db, workspace, source.id)
    rules = (
        revision_rules(workspace_revision(db, workspace, layout.revision_id))
        if layout.revision_id
        else {}
    )
    result = verified_result(db, actor, row, preview_request(layout.profile, timezone, rules))
    assert result.result is not None
    refusal = SourceFilePreview.model_validate_json(result.result).refusal
    if refusal and refusal.code in QUESTIONS:
        raise Refusal(
            RefusalKind.INVALID,
            refusal.code,
            message=refusal.message,
            detail_fields=refusal.context,
        )
    return True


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
        Refusal: ``422 layout_profile_invalid`` for an inline profile not grammar 1.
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


def parse_assay_reader(
    raw: str | None, file_kind: str, profile: LayoutProfile | None
) -> ReaderOptions | None:
    """Return the analyser reader the ``assay_reader`` field names, or None when it is absent.

    Raises:
        Refusal: ``422 assay_reader_invalid`` when the field comes with another file
            kind or a layout profile, is too long, or does not validate.
    """
    if raw is None:
        return None
    if file_kind != "assay" or profile is not None:
        raise Refusal(
            RefusalKind.INVALID,
            "assay_reader_invalid",
            message="assay_reader applies only to file_kind 'assay' without a layout_profile",
            file_kind=file_kind,
        )
    if len(raw.encode("utf-8")) > ASSAY_READER_MAX_BYTES:
        raise Refusal(
            RefusalKind.INVALID,
            "assay_reader_invalid",
            message=f"assay_reader is longer than {ASSAY_READER_MAX_BYTES} bytes",
            limit=ASSAY_READER_MAX_BYTES,
        )
    try:
        return _ASSAY_READERS.validate_json(raw)
    except ValidationError as exc:
        raise Refusal(
            RefusalKind.INVALID,
            "assay_reader_invalid",
            message=(
                'assay_reader must be {"reader": "cedex_bio_ht", "vi_cell_xr" or "nucleoview", '
                '"analytes": {test code or result key: metric code or null}}'
            ),
            errors=[error["msg"] for error in exc.errors()[:20]],
        ) from exc


def ambr_interpretation(
    package: IO[bytes], timezone: str | None, options: AmbrUploadOptions
) -> SourceInterpretation:
    """Return the interpretation of a station ZIP under the requested channels and interval.

    Raises:
        Refusal: ``422`` with the ``ambr_*`` code of a refused package or option.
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
