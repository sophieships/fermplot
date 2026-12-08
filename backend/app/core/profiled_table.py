"""Record producers for time-series exports read under a layout profile."""

from __future__ import annotations

from datetime import datetime
from functools import cached_property
from typing import ClassVar, Self

from sqlalchemy.orm import Session

from app.core.csv_processor import CSVProcessor
from app.core.layout_profile.executor import MAX_RECORDS, execute
from app.core.layout_profile.grammar import LayoutProfile, canonical_json, parse_profile
from app.core.layout_profile.refusal import LayoutRefusal, bound_refusal, cell_refusal, echo
from app.core.record_producers import (
    OriginKind,
    ParseResult,
    RawRecord,
    implements,
    unsupported_interpretation_result,
)
from app.core.source_file import SourceFileError, read_source_bytes
from app.core.source_interpretation import (
    InterpretationSource,
    SourceInterpretation,
    stored_interpretation,
)

PARSER_VERSION = "fermplot_table_v2"
V1_PARSER_VERSION = "fermplot_table_v1"
TIMESTAMP_POLICY = "declared_format_v1"
LAYOUT_UNIT_CHANGED = "layout_unit_changed"

# The widths of measurements_raw's columns; app.core does not import the models.
CHANNEL_CHARS = 255
TIME_CHARS = 100
VALUE_CHARS = 500


def profiled_interpretation(profile: LayoutProfile, timezone: str | None) -> SourceInterpretation:
    """Return the interpretation of a time-series upload read under ``profile``."""
    return SourceInterpretation(
        kind="timeseries",
        timezone=timezone,
        timestamp_policy=TIMESTAMP_POLICY,
        parser_version=PARSER_VERSION,
        options=canonical_json(profile),
    )


def _failure(refusal: LayoutRefusal | SourceFileError) -> ParseResult:
    return {
        "success": False,
        "error": str(refusal),
        "error_code": refusal.code,
        "error_context": refusal.context,
        "raw_records": [],
        "metadata": {},
    }


def _too_wide(
    record: RawRecord, find: tuple[str, ...], tag: int | None, header_row: int
) -> LayoutRefusal | None:
    """Return the refusal of the record's first text that is wider than its stored column.

    A wide table's channel is named by its header, so a long name is the header row's cell.
    """
    row = record["row_index"] + 1
    cells = (
        (
            "channel_chars",
            CHANNEL_CHARS,
            record["column_name"],
            (header_row, record["column_position"]) if tag is None else (row, tag),
        ),
        ("time_chars", TIME_CHARS, record["time_raw"], (row, record["time_column_position"])),
        ("value_chars", VALUE_CHARS, record["value_raw"], (row, record["column_position"])),
    )
    for bound, limit, text, (cell_row, position) in cells:
        if len(text) > limit:
            return bound_refusal(
                bound,
                limit,
                len(text),
                row=cell_row,
                column=echo(find[position]),
                column_position=position,
                value=echo(text),
            )
    return None


def _unstorable(profile: LayoutProfile, result: ParseResult) -> LayoutRefusal | None:
    """Return the refusal of the first record its channel cannot store, if any."""
    find = profile.read_header()
    tag = next(iter(profile.positions("tag")), None)
    unit_column = next(iter(profile.positions("unit")), None)
    header_row = result["metadata"]["accounting"]["header_row"]
    first_units: dict[str, tuple[int, str | None]] = {}
    for record in result["raw_records"]:
        refusal = _too_wide(record, find, tag, header_row)
        if refusal is not None:
            return refusal
        if unit_column is None:
            continue
        row_index = record["row_index"]
        name = record["column_name"]
        unit = record.get("channel_descriptor", {}).get("unit")
        first_row_index, first_unit = first_units.setdefault(name, (row_index, unit))
        if unit != first_unit:
            return cell_refusal(
                LAYOUT_UNIT_CHANGED,
                f"differs from {echo(first_unit or '')!r}, the unit of {echo(name)!r} in row "
                f"{first_row_index + 1}",
                row_index=row_index,
                column=find[unit_column],
                column_position=unit_column,
                field="unit",
                text=unit or "",
                channel=echo(name),
                first_row=first_row_index + 1,
                first_value=echo(first_unit or ""),
            )
    return None


class ProfiledTableProducer:
    """Read an export under the layout profile its stored interpretation holds."""

    parser_version = PARSER_VERSION
    timestamp_policy = TIMESTAMP_POLICY
    source_format: ClassVar[str] = "profiled table"
    column_noun: ClassVar[str] = "channels"
    retain_missing_markers: ClassVar[bool] = True

    def __init__(
        self,
        db: Session | None,
        interpretation: SourceInterpretation,
        origin_ts_utc: datetime | None = None,
        origin_kind: OriginKind | None = None,
        max_records: int = MAX_RECORDS,
    ) -> None:
        self.db = db
        self.interpretation = interpretation
        self.origin_ts_utc = origin_ts_utc
        self.origin_kind = origin_kind
        self.max_records = max_records

    @classmethod
    def for_interpretation(
        cls,
        db: Session,
        interpretation: SourceInterpretation,
        origin_ts_utc: datetime | None,
        origin_kind: OriginKind | None,
    ) -> Self:
        """Build the producer for one stored layout interpretation and run origin."""
        return cls(db, interpretation, origin_ts_utc, origin_kind)

    def parse_to_raw(self, file_path: str, *, expected_checksum: str | None = None) -> ParseResult:
        """Read the stored file under the stored profile into raw records.

        Returns:
            A successful result with a record for every value cell the profile reads, or a
            failure whose code names the rule and whose context names the cell.
        """
        if not implements(self, self.interpretation):
            return unsupported_interpretation_result(self.interpretation)
        try:
            profile = self._profile
        except LayoutRefusal:
            return unsupported_interpretation_result(self.interpretation)
        try:
            data, _ = read_source_bytes(file_path, expected_checksum)
        except SourceFileError as refusal:
            return _failure(refusal)
        result = execute(
            data,
            profile,
            timezone=self.interpretation.timezone,
            origin_ts_utc=self.origin_ts_utc,
            origin_kind=self.origin_kind,
            max_records=self.max_records,
            retain_missing_markers=self.retain_missing_markers,
        )
        if not result["success"]:
            return result
        refusal = _unstorable(profile, result)
        return result if refusal is None else _failure(refusal)

    def resolve_variable(self, column_name: str) -> tuple[str, str, list[str] | None]:
        """Resolve a header, or a long table's tag, the way a plain CSV header resolves."""
        return CSVProcessor(
            db=self.db, require_db=True, allow_metric_creation=False
        ).resolve_variable(column_name)

    def column_label(self, column_name: str) -> str:
        """Return the header text or tag, which is already the channel's own name."""
        return column_name

    @cached_property
    def _profile(self) -> LayoutProfile:
        return parse_profile(self.interpretation.options or "")

    def channel_header(self, column_name: str) -> str:
        """Return the value column's header for a wide channel or long-table tag."""
        profile = self._profile
        if profile.shape == "wide":
            return column_name
        return profile.read_header()[profile.positions("value")[0]]


class ProfiledTableV1Producer(ProfiledTableProducer):
    """Read a source stored under ``fermplot_table_v1``, which skips missing markers."""

    parser_version = V1_PARSER_VERSION
    retain_missing_markers = False


def profiled_channel_header(
    db: Session, source: InterpretationSource, column_name: str
) -> str | None:
    """Read a profiled channel's value header from its stored layout."""
    if source.parser_version not in (PARSER_VERSION, V1_PARSER_VERSION):
        return None
    return ProfiledTableProducer(db, stored_interpretation(source)).channel_header(column_name)
