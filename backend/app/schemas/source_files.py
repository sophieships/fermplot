"""Staged source files as their workspace reads them, inspects and previews them."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator

from app.core.layout_profile import Container, HeaderRows, QuestionKind, SheetKind, Unlikely
from app.core.source_interpretation import SourceKind
from app.core.timezone import validate_iana_timezone
from app.models.domain import ChannelIgnoreReason
from app.schemas.assay_reader_keys import AssayReaderName
from app.schemas.channel_rules import CHANNEL_RULES_MAX, ChannelName, ChannelRules
from app.schemas.common import Closed, CommandReceiptRead, Digest, ResponseModel
from app.schemas.source_profile_matches import LibraryMatchRead, SourceProfileMatchRead

SOURCE_FILE_PAGE_MAX = 100
PREVIEW_BODY_BYTES = 520 * 1024
TIMEZONE_CHARS = 64


class InboxOrigin(Closed):
    folder: str
    path_id: Digest
    version: int


class ImportedVersion(Closed):
    version: int
    run_id: UUID
    processing: bool


class IngestedSourceRead(Closed):
    """A matching source and the run where it can be opened."""

    id: UUID
    name: str
    run_id: UUID
    status: Literal["processing", "completed", "failed"] | None = None


class InboxReading(InboxOrigin):
    same_file: IngestedSourceRead | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    previous: ImportedVersion | None = Field(default=None, exclude_if=lambda value: value is None)
    layout: str | None
    file_kind: SourceKind | None
    reader: AssayReaderName | None
    suggestion: AssayReaderName | None


class SourceFileRead(Closed, ResponseModel):
    """A staged source file, unparsed, with the time after which it is gone.

    ``duplicate`` says whether a data source of the workspace holds the same bytes, or an
    earlier staged file does; a batch skips such a file.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    original_name: str
    inbox: InboxReading | None = Field(default=None, exclude_if=lambda value: value is None)
    size_bytes: int
    sha256: Digest
    media_type: str
    staged_by: str
    created_at: datetime
    expires_at: datetime
    layout_fingerprint: str | None
    duplicate: Literal["staged", "ingested"] | None = None


class ImportedSeriesRead(Closed):
    """The shared layout and series already read from these bytes."""

    layout: dict[str, Any]
    labels: list[str]


class SourceFileDetailRead(SourceFileRead):
    """A staged file and the source whose bytes it matches, if any."""

    ingested_source: IngestedSourceRead | None
    imported_series: ImportedSeriesRead | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class SourceFilePage(Closed, ResponseModel):
    """One page of staged source files with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[SourceFileRead]
    next_cursor: str | None


class SourceFileCount(Closed):
    """How many unexpired staged source files a profile revision reads exactly."""

    count: int = Field(ge=0)


class SourceFileResultRead(Closed):
    """Reference to the staged source file a command staged or deleted."""

    kind: Literal["staged_source_file"]
    id: UUID


class SourceFileReceiptRead(CommandReceiptRead[SourceFileResultRead], Closed):
    """Reference-only receipt shared by first execution and retained replay."""


class SourceCellRead(Closed):
    """A cell of the file: its one-based row, zero-based column and text."""

    row: int
    column: int
    text: str


class SampleRowRead(Closed):
    """One row of the file: its one-based physical line and its cells in column order."""

    row: int
    cells: list[str]


class TableChoiceRead(Closed):
    """A table to inspect again from: its sheet, when the file has sheets, and header row."""

    sheet: str | None
    header_row: int


class OptionRead(Closed):
    """One answer to a question and the profile fields, by path, it sets.

    A ``table`` option that sets nothing is another table: the file is inspected again
    with its ``sheet`` and ``header_row``.
    """

    id: str
    label: str
    sets: dict[str, Any]
    explains: int | None
    table: TableChoiceRead | None


class QuestionRead(Closed):
    """A fact the file leaves open, its answers and the cells that show why."""

    id: str
    kind: QuestionKind
    columns: list[int]
    options: list[OptionRead]
    evidence: list[SourceCellRead]
    per_column: bool


class ProposalRead(Closed):
    """The draft profile's settled fields by path, its questions and the cells behind it."""

    fields: dict[str, Any]
    questions: list[QuestionRead]
    evidence: dict[str, list[SourceCellRead]]
    defaults: list[QuestionRead] = Field(
        default_factory=list, description="Editable choices, selected option first."
    )


class UnitRef(Closed):
    """A catalogue unit by identity and symbol."""

    id: UUID
    symbol: str


class MetricRef(Closed):
    """A catalogue metric by identity, code and name."""

    id: UUID
    code: str
    name: str


class MetricCandidateRead(Closed):
    """A metric a channel's name resembles, with its score and canonical unit."""

    metric: MetricRef
    score: float
    canonical_unit: UnitRef | None


class ChannelCandidatesRead(Closed):
    """The metrics a channel's name resembles, best first; none is applied.

    ``column_position`` is the column the name is read from: a value column's header, or
    a long table's tag column.
    """

    channel: str
    column_position: int
    candidates: list[MetricCandidateRead]


class SourceFileRefusalRead(Closed):
    """Why the file was refused: the code, the message and the cell or bound it names."""

    code: str
    message: str
    context: dict[str, Any]


class TableRead(Closed):
    """A table a sheet may hold: where its header starts and how far its readings reach.

    Rows are one-based and columns are letters; ``timed`` says a column reads as times.
    """

    header_row: int
    header_rows: HeaderRows
    units_row: bool
    last_row: int
    first_column: str
    last_column: str
    title: str | None = Field(default=None, exclude_if=lambda value: value is None)
    timed: bool


class SheetRead(Closed):
    """One sheet of a workbook, why it is unlikely to hold run data, and its tables.

    ``unlikely`` is ``name`` for a readme, notes, description, calibration or settings
    sheet, ``text`` for a few rows of mostly text, ``empty``, or ``unreadable`` with the
    ``refusal`` that kept it from being read.
    """

    name: str
    kind: SheetKind
    hidden: bool
    rows: int
    columns: int
    unlikely: Unlikely | None
    tables: list[TableRead]
    refusal: SourceFileRefusalRead | None


class SourceFileInspection(Closed, ResponseModel):
    """A staged file's table, its draft layout profile, the profiles it matches and suggestions.

    A workbook lists every sheet and the sets of sheets that share one layout;
    ``header_row`` is the one-based row the drafted header starts at.
    ``layout_fingerprint`` is the fingerprint of the table an exact match reads, else of
    the drafted table. ``matches`` lists the live profiles whose latest approved revision
    the file matches; ``matches_limited`` is true when more profiles were left uncompared.
    """

    schema_version: Literal[1] = 1
    id: UUID
    sha256: Digest
    container: Container | None
    header_row: int | None
    sheets: list[SheetRead]
    groups: list[list[str]]
    sample: list[SampleRowRead]
    accepted_readers: list[Literal["timeseries", "assay"]] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    has_resolved_metric: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    vessels: list[str] = Field(default_factory=list, exclude_if=lambda values: not values)
    suggested_profile_name: str | None = Field(default=None, exclude_if=lambda value: value is None)
    proposal: ProposalRead | None
    channels: list[ChannelCandidatesRead]
    refusal: SourceFileRefusalRead | None
    layout_fingerprint: str | None
    matches: list[SourceProfileMatchRead]
    matches_limited: bool
    library: list[LibraryMatchRead] = Field(
        default_factory=list, exclude_if=lambda items: not items
    )


class SourceFilePreviewRequest(Closed):
    """The layout profile and channel rules to read a staged file under, and its zone."""

    layout_profile: dict[str, Any]
    omission_offset: int = Field(default=0, ge=0, strict=True)
    channels: ChannelRules = Field(default_factory=dict)
    timezone: str | None = Field(default=None, min_length=1, max_length=TIMEZONE_CHARS)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None:
            validate_iana_timezone(value)
        return value


class ReadingRead(Closed):
    """One reading: its one-based row, its time on the file's own axis and its value."""

    row: int
    time_hours: float
    ts_utc: datetime | None
    value: float | None
    value_raw: str


class ChannelBindingRead(Closed):
    """The metric and unit normalisation binds a channel to."""

    metric: MetricRef | None
    method: str
    confidence: float
    candidates: list[str] | None
    unit_resolution: str
    unit: UnitRef | None


class SeriesRead(Closed):
    """One channel as the file reads it, and what normalisation binds it to.

    ``binding`` is absent for a channel normalisation skips. ``unit_symbol`` is absent when
    the file states no unit, or one long enough for the reader's cut to have changed it.
    ``first`` and ``last`` are its earliest and latest readings. ``withheld`` is the reason
    scientific eligibility gives the channel once ingested, absent when run data would admit
    it or the channel binds no metric, or ``layout_unit_conflict`` for a channel stating a
    unit its rule contradicts. ``ignore_reason`` is the reason a channel rule ignores the
    channel, which then has no binding.
    """

    channel: str
    column_position: int
    unit_symbol: str | None
    record_count: int
    first: ReadingRead
    last: ReadingRead
    binding: ChannelBindingRead | None
    withheld: str | None
    ignore_reason: ChannelIgnoreReason | None


class BlockRowRead(SampleRowRead):
    """A physical line of a stacked file and its place in the proposed selection."""

    marker: str | None
    scope: Literal["selected", "other", "unread", "outside"]


class SourceMarkRead(Closed):
    column: int
    reason: Literal["bad", "questionable", "placeholder"]
    count: int
    rows: list[int]


class OmittedReading(Closed):
    note: str | None = Field(default=None, exclude_if=lambda note: note is None)
    row: int
    cell: str
    channel: str
    text: str
    time_text: str


class OmissionCount(Closed):
    channel: str
    text: str
    count: int


class ImportOmission(Closed):
    common: list[OmissionCount] = Field(default_factory=list, exclude_if=lambda v: not v)
    code: str
    reason: str
    sheet: str | None
    count: int
    items: list[OmittedReading]


class ClockReviewRead(Closed):
    sha256: str
    column: int
    row: int
    recorded_at: datetime
    start_at: datetime | None
    shift_seconds: float


class AccountingRead(Closed, ResponseModel):
    """Where every row of the file went; a workbook's sheet facts beside them.

    ``unread_row_numbers`` are the one-based rows ``unread_rows`` leaves unread, in file order.
    ``unread_sample`` holds the first of them with their cells, as an inspection's sample
    shows a row, within the bounds ``layout-profiles.md`` states.
    """

    total_rows: int
    preamble_rows: int
    first_column: int
    preamble_sample: list[SourceCellRead]
    selected_sample: list[SourceCellRead]
    header_row: int
    units_row: int | None
    clock_review: ClockReviewRead | None = Field(default=None, exclude_if=lambda v: v is None)
    omissions: list[ImportOmission] = Field(default_factory=list, exclude_if=lambda v: not v)
    missing_channels: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    rows_lost: int = Field(default=0, exclude_if=lambda v: not v)
    rows_read: int
    rows_excluded: int
    rows_unread: int
    blank_rows: int
    unread_row_numbers: list[int]
    unread_sample: list[SampleRowRead]
    source_marks: list[SourceMarkRead] = Field(default_factory=list)
    rows_outside_block: int | None = None
    block_sample: list[BlockRowRead] = Field(default_factory=list)
    sheet: str | None = None
    sheet_hidden: bool | None = None
    date_epoch: int | None = None
    header_rows: int | None = None
    hidden_rows: int | None = None
    hidden_columns: int | None = None
    excel_time_rows: tuple[int, int] | None = None


class SourceFilePreview(Closed, ResponseModel):
    """A staged file read under a layout profile, with no scientific write.

    ``preview_digest`` names what the preview shows: the file, the profile, the reader's
    version, the zone and each channel's binding with its catalogue fingerprints.
    """

    schema_version: Literal[1] = 1
    id: UUID
    sha256: Digest
    profile_digest: Digest
    preview_digest: Digest
    layout_fingerprint: str | None = None
    series: list[SeriesRead]
    accounting: AccountingRead | None
    refusal: SourceFileRefusalRead | None


class SourceFileSeriesRequest(Closed):
    """A layout profile that names a series key or series labels and selects none."""

    layout_profile: dict[str, Any]


class SeriesCountRead(Closed):
    """One series of the file, as a split would select it, and the data rows it holds."""

    label: str
    row_count: int


class SourceFileSeriesRead(Closed):
    """The file's series in file order, or the refusal ingestion would record for its rows."""

    id: UUID
    sha256: Digest
    profile_digest: Digest
    series: list[SeriesCountRead]
    refusal: SourceFileRefusalRead | None


class SpecifiedSchemaRequest(Closed):
    """A worksheet choice and explicit, per-header acceptances for this file."""

    omission_offset: int = Field(default=0, ge=0, strict=True)

    timezone: str = Field(min_length=1, max_length=TIMEZONE_CHARS)
    sheet: str | None = Field(default=None, min_length=1, max_length=31)
    corrections: dict[ChannelName, ChannelName] = Field(
        default_factory=dict, max_length=CHANNEL_RULES_MAX
    )

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str) -> str:
        validate_iana_timezone(value)
        return value


class SpecifiedSchemaColumn(Closed):
    header: str
    matched: bool
    suggestion: str | None


class SpecifiedSchemaUpload(Closed):
    """The reviewed file layout and pinned bindings to submit with the staged file."""

    sheet: str | None = Field(max_length=31)
    header: list[ChannelName] = Field(min_length=2, max_length=CHANNEL_RULES_MAX + 1)
    channels: ChannelRules
    corrections: dict[ChannelName, ChannelName] = Field(max_length=CHANNEL_RULES_MAX)
    preview_digest: Digest


class SpecifiedSchemaReview(Closed, ResponseModel):
    sheets: list[str]
    sheet: str | None
    columns: list[SpecifiedSchemaColumn]
    problem: str | None
    preview: SourceFilePreview | None
    upload: SpecifiedSchemaUpload | None


class SourcePreviewPending(Closed):
    job_id: UUID
    state: Literal["queued", "running"]
