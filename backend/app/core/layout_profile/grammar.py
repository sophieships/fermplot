from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from typing import Annotated, Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from app.core.digests import UTF8_COMPACT, canonical_bytes, sha256_hex
from app.core.layout_profile.blocks import Blocks, ReadBlock
from app.core.layout_profile.columns import (
    AnalyteColumn,
    Column,
    NumberFormat,
    Selection,
    SeriesKeyColumn,
    SourceQuality,
    TimeColumn,
    Timestamp,
    ValueColumn,
)
from app.core.layout_profile.grammar_model import GrammarModel
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal, echo

MAX_COLUMNS = 4_096
MAX_SHEET_NAME_CHARS = 31
REPORTED_PROBLEM_LIMIT = 20
UNREAD_TEXTS = 100
UNREAD_TEXT_CHARS = 100

Encoding = Literal["utf-8", "utf-16", "cp1252", "latin-1"]
Delimiter = Literal["comma", "semicolon", "tab", "pipe"]
Units = Literal["none", "in_header", "row_below_header"]


class DelimitedContainer(GrammarModel):
    """How the bytes become rows: a delimited text file in one declared encoding."""

    kind: Literal["delimited"]
    encoding: Encoding
    delimiter: Delimiter


class WorkbookContainer(GrammarModel):
    """How the bytes become rows: one named sheet of an Excel workbook.

    With two header rows, the upper one holds group labels over the lower one's names.
    """

    kind: Literal["workbook"]
    sheet: str = Field(min_length=1, max_length=MAX_SHEET_NAME_CHARS)
    header_rows: Literal[1, 2]


Container = Annotated[DelimitedContainer | WorkbookContainer, Field(discriminator="kind")]


class Header(GrammarModel):
    """The header row, found as the first row whose trimmed cells equal ``find``."""

    find: tuple[str, ...] = Field(min_length=1, max_length=MAX_COLUMNS)

    unnamed: bool = Field(default=False, exclude_if=lambda v: not v)
    across: int | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)
    end_row: int | None = Field(default=None, ge=2, exclude_if=lambda v: v is None)
    repeat: bool = Field(default=False, exclude_if=lambda v: not v)

    @field_validator("find")
    @classmethod
    def _trimmed(cls, find: tuple[str, ...]) -> tuple[str, ...]:
        padded = [index for index, cell in enumerate(find) if cell != cell.strip()]
        if padded:
            raise ValueError(f"header cells {padded} have surrounding whitespace")
        return find


class Series(GrammarModel):
    """The one series a file is read for: a series key's value or a value column's label."""

    select: str = Field(min_length=1)

    @field_validator("select")
    @classmethod
    def _trimmed(cls, select: str) -> str:
        if select != select.strip():
            raise ValueError("the selected series has surrounding whitespace")
        return select


class UnreadRows(GrammarModel):
    """Skip rows whose trimmed ``columns[column]`` cell matches ``texts`` (case-sensitive)."""

    column: int = Field(ge=0)
    texts: tuple[Annotated[str, Field(min_length=1, max_length=UNREAD_TEXT_CHARS)], ...] = Field(
        min_length=1, max_length=UNREAD_TEXTS
    )

    reading: str | None = Field(
        default=None, min_length=1, max_length=UNREAD_TEXT_CHARS, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _reading(self) -> Self:
        if self.reading is not None and (
            self.reading != self.reading.strip() or self.reading in self.texts
        ):
            raise ValueError("the reading type must be trimmed and distinct from unread texts")
        return self

    @field_validator("texts")
    @classmethod
    def _distinct_texts(cls, texts: tuple[str, ...]) -> tuple[str, ...]:
        padded = sorted(text for text in texts if text != text.strip())
        if padded:
            raise ValueError(f"unread texts {padded} have surrounding whitespace")
        repeated = sorted(text for text, count in Counter(texts).items() if count > 1)
        if repeated:
            raise ValueError(f"unread texts {repeated} repeat")
        return tuple(sorted(texts))

    def holds(self, text: str) -> bool:
        return text.strip() in self.texts


class TableLayout(GrammarModel):
    """A closed, frozen description of one export's layout.

    ``columns[i]`` is the role of ``header.find[i]``; a value column's ``time_column``
    is the position of its time column in that list.
    """

    grammar_version: int = Field(ge=1, le=1)
    container: Container
    header: Header
    units: Units
    quality: SourceQuality | None = Field(default=None, exclude_if=lambda value: value is None)
    number: NumberFormat
    columns: tuple[Column, ...]
    shape: Literal["wide", "long"]
    series: Series | None = None
    # Omit when None so profiles without optional fields keep their canonical digest.
    unread_rows: UnreadRows | None = Field(default=None, exclude_if=lambda rule: rule is None)
    blocks: Blocks | None = Field(default=None, exclude_if=lambda rule: rule is None)

    def positional(self) -> bool:
        return (
            self.header.unnamed
            or self.header.end_row is not None
            or self.quality is not None
            or any(
                isinstance(c, SeriesKeyColumn) and bool(c.restarts or c.parts) for c in self.columns
            )
        )

    def read_block(self) -> ReadBlock | None:
        """Return the block a reading reads: the selected series', else the first by marker."""
        if self.blocks is None:
            return None
        if self.series is None:
            return self.blocks.read[0]
        return next(block for block in self.blocks.read if block.label == self.series.select)

    def read_header(self) -> tuple[str, ...]:
        """Return the header of the table a reading finds: its block's own, or ``header.find``."""
        block = self.read_block()
        return self.header.find if block is None or block.header is None else block.header

    def positions(self, role: str) -> list[int]:
        return [index for index, column in enumerate(self.columns) if column.role == role]

    def labels(self) -> dict[int, str]:
        return {
            index: column.series
            for index, column in enumerate(self.columns)
            if isinstance(column, ValueColumn) and column.series is not None
        }

    def outside_selection(self) -> Selection:
        return Selection() if self.series is None else self.outside_series({self.series.select})

    def outside_series(self, series: Collection[str]) -> Selection:
        """Keep series keys, identifiers and unread-row labels readable outside the selection."""
        key = next(iter(self.positions("series_key")), None)
        if key is not None:
            column = self.columns[key]
            if isinstance(column, SeriesKeyColumn) and (column.parts or column.restarts):
                return Selection()
            checked = {key, *self.positions("identifier")}
            if self.unread_rows is not None:
                checked.add(self.unread_rows.column)
            elsewhere = frozenset(range(len(self.columns))) - checked
            return Selection(key=key, series=frozenset(series), elsewhere=elsewhere)
        labels = self.labels()
        if not labels:
            return Selection()
        read: set[int] = set()
        for index, column in enumerate(self.columns):
            if isinstance(column, ValueColumn) and column.series in series:
                read.update((index, column.time_column))
        measured = (*self.positions("time"), *labels)
        return Selection(unread=frozenset(index for index in measured if index not in read))


class LayoutProfile(TableLayout):
    target: Literal["timeseries", "samples"]

    def _headers(self) -> list[tuple[str, tuple[str, ...]]]:
        own = [] if self.blocks is None else self.blocks.read
        return [
            ("", self.header.find),
            *((f"read block {b.marker!r}: ", b.header) for b in own if b.header is not None),
        ]

    @model_validator(mode="after")
    def _roles_fit(self) -> Self:
        find = self.header.find
        if self.quality:
            self.quality.validate_positions(len(find))
        if self.header.unnamed and (
            self.header.repeat
            or self.header.across is not None
            or self.blocks
            or self.units != "none"
            or self.shape != "wide"
            or self.target != "timeseries"
            or self.unread_rows
            or (isinstance(self.container, WorkbookContainer) and self.container.header_rows != 1)
        ):
            raise ValueError("headerless data needs a single wide table without units")
        if self.header.across is not None and (
            self.header.repeat
            or self.unread_rows
            or self.blocks
            or self.units == "row_below_header"
            or self.target != "timeseries"
            or self.positions("time") != [0]
            or self.shape != "wide"
        ):
            raise ValueError("time across columns needs a single wide table starting with time")
        for where, cells in self._headers():
            if len(self.columns) != len(cells):
                raise ValueError(
                    f"{where}columns gives {len(self.columns)} roles for {len(cells)} header cells"
                )
            blank = [i for i, c in enumerate(cells) if not c and self.columns[i].role != "unread"]
            if blank:
                raise ValueError(f"{where}blank header cells {blank} are not unread")
        if self.unread_rows is not None and self.unread_rows.column >= len(find):
            raise ValueError(
                f"unread_rows names column {self.unread_rows.column} of {len(find)} header cells"
            )
        if (
            self.unread_rows
            and self.unread_rows.reading is not None
            and self.container.kind != "delimited"
        ):
            raise ValueError("record types require a delimited file")
        times = set(self.positions("time"))
        values = self.positions("value")
        for column in self.columns:
            if isinstance(column, TimeColumn) and isinstance(column.time, Timestamp):
                clock = column.time.clock_column
                if clock is not None and clock not in self.positions("unread"):
                    raise ValueError("A separate clock must name a companion column")
        if not times:
            raise ValueError("no column has the time role")
        clocks = [
            (i, c.time.zero()) for i, c in enumerate(self.columns) if isinstance(c, TimeColumn)
        ]
        other = next(((i, zero) for i, zero in clocks if zero != clocks[0][1]), None)
        if other is not None:
            (first, zero), (second, other_zero) = clocks[0], other
            raise ValueError(
                f"time column {first} {find[first]!r} holds {zero} and time column {second} "
                f"{find[second]!r} holds {other_zero}, which share no zero"
            )
        for index in values:
            column = self.columns[index]
            if isinstance(column, ValueColumn) and column.time_column not in times:
                raise ValueError(f"value column {index} names column {column.time_column}: no time")
        for c in self.columns:
            if isinstance(c, SeriesKeyColumn) and any(
                i >= len(find) or self.columns[i].role != "unread" for i in c.parts
            ):
                raise ValueError("check the other columns of the vessel key")
        if len(self.positions("series_key")) > 1:
            raise ValueError("more than one column has the series_key role")
        if (
            (self.header.repeat or (self.blocks and self.blocks.source == "headers"))
            and isinstance(self.container, WorkbookContainer)
            and self.container.header_rows != 1
        ):
            raise ValueError("repeated tables require a single header row")
        if self.header.repeat and (
            self.blocks
            or self.unread_rows
            or self.units == "row_below_header"
            or self.target != "timeseries"
        ):
            raise ValueError("joined tables require one header row and no other row rules")
        if self.blocks is not None:
            self._blocks_fit(self.blocks)
        labels = self.labels()
        if labels:
            self._labels_fit(values, labels)
        elif self.series is not None and not self.positions("series_key") and not self.blocks:
            raise ValueError(
                "series selects a value but no column has the series_key role or a series label"
            )
        if self.target == "samples":
            self._samples_fit(times, values)
        elif any(
            self.positions(role)
            for role in (
                "sample_code",
                "analyte",
                "sample_volume",
                "withdrawal_kind",
                "sample_storage",
                "aliquot",
                "injection",
                "repeat",
            )
        ):
            raise ValueError("Sample and assay columns require a samples target")
        elif self.shape == "wide":
            self._wide_fits(values)
        else:
            self._long_fits(values)
        return self

    def _labels_fit(self, values: list[int], labels: dict[int, str]) -> None:
        first = min(labels)
        unlabelled = [index for index in values if index not in labels]
        if unlabelled:
            raise ValueError(
                f"value column {unlabelled[0]} declares no series, but value column {first} does"
            )
        if self.shape != "wide" or self.target != "timeseries":
            raise ValueError(
                f"value column {first} declares a series, which only a wide timeseries table reads"
            )
        keys = self.positions("series_key")
        if keys:
            raise ValueError(
                f"column {keys[0]} has the series_key role, but value columns declare their series"
            )
        if self.series is not None and self.series.select not in labels.values():
            raise ValueError(
                f"series selects {self.series.select!r}, which no value column declares"
            )

    def _blocks_fit(self, blocks: Blocks) -> None:
        if (
            self.container.kind != "delimited" and blocks.source is None
        ) or self.target != "timeseries":
            raise ValueError("blocks are read only from a delimited file for a timeseries target")
        if blocks.source == "sheets" and (
            not isinstance(self.container, WorkbookContainer)
            or self.container.sheet not in blocks.markers()
            or (self.series is not None and self.container.sheet != self.series.select)
        ):
            raise ValueError("select one of the named vessel sheets")
        if self.positions("series_key") or self.labels():
            raise ValueError("blocks name the series, so no column has a series_key or label")
        if self.unread_rows is not None:
            raise ValueError("a profile with blocks has no unread_rows")
        if self.series is not None and self.series.select not in {b.label for b in blocks.read}:
            raise ValueError(f"series selects {self.series.select!r}, which no block names")

    def _wide_fits(self, values: list[int]) -> None:
        if not values:
            raise ValueError("a wide table has no value column")
        if self.positions("tag") or self.positions("unit"):
            raise ValueError("a wide table has no tag or unit column")
        labels = self.labels()
        for where, cells in self._headers():
            names = Counter((labels.get(index), cells[index]) for index in values)
            repeated = sorted(name for (_, name), count in names.items() if count > 1)
            if repeated:
                raise ValueError(
                    f"{where}value columns of one series repeat the header text {repeated}"
                )

    def _samples_fit(self, times: set[int], values: list[int]) -> None:
        if self.shape != "wide":
            raise ValueError("a samples table is wide")
        if len(times) != 1 or len(self.positions("sample_code")) != 1:
            raise ValueError("a samples table has exactly one time and one sample_code column")
        if values or self.positions("tag") or self.positions("unit"):
            raise ValueError("a samples table reads analyte columns, not value, tag or unit ones")
        for role in (
            "sample_volume",
            "withdrawal_kind",
            "sample_storage",
            "aliquot",
            "injection",
            "repeat",
        ):
            if len(self.positions(role)) > 1:
                raise ValueError(f"a samples table can have at most one {role} column")
        metrics = Counter(c.metric for c in self.columns if isinstance(c, AnalyteColumn))
        if not metrics:
            raise ValueError("a samples table has no analyte column")
        repeated = sorted(metric for metric, count in metrics.items() if count > 1)
        if repeated:
            raise ValueError(f"analyte columns repeat the metric {repeated}")

    def _long_fits(self, values: list[int]) -> None:
        if len(values) != 1 or len(self.positions("tag")) != 1:
            raise ValueError("a long table has exactly one tag column and one value column")
        if len(self.positions("unit")) > 1:
            raise ValueError("a long table has at most one unit column")
        if self.units != "none":
            raise ValueError("a long table takes its units from a unit column, so units is none")


def parse_profile(text: str | bytes) -> LayoutProfile:
    """Parse a grammar v1 JSON document into a LayoutProfile.

    Raises:
        LayoutRefusal: ``layout_profile_invalid`` when the document is not grammar 1.
    """
    try:
        return LayoutProfile.model_validate_json(text)
    except ValidationError as exc:
        problems = [
            {
                "loc": ".".join(str(part) for part in error["loc"]),
                "message": echo(error["msg"]),
            }
            for error in exc.errors(include_url=False)[:REPORTED_PROBLEM_LIMIT]
        ]
        first = problems[0]
        raise LayoutRefusal(
            LAYOUT_PROFILE_INVALID,
            f"The layout profile is not grammar version 1: {first['loc']}: {first['message']}",
            {"problems": problems, "problem_count": exc.error_count()},
        ) from exc


def select_series(profile: LayoutProfile, select: str) -> LayoutProfile:
    """Read just the named series."""
    document = profile.model_dump()
    if profile.blocks and profile.blocks.source == "sheets":
        document["container"]["sheet"] = select
    return LayoutProfile.model_validate({**document, "series": {"select": select}})


def require_splittable(profile: LayoutProfile) -> None:
    """Reject profiles without a usable series key."""
    if profile.target != "timeseries":
        problem = f"A {profile.target} layout_profile is not split into series"
    elif profile.series is not None:
        problem = "A layout_profile that selects a series is not split"
    elif not profile.labels() and not profile.positions("series_key") and not profile.blocks:
        problem = "A layout_profile with no series_key column, series label or block has no series"
    else:
        return
    raise LayoutRefusal(LAYOUT_PROFILE_INVALID, problem, {})


def canonical_json(profile: LayoutProfile) -> str:
    """Return the profile's canonical JSON: sorted keys, no whitespace, non-ASCII kept."""
    return canonical_bytes(profile.model_dump(mode="json"), UTF8_COMPACT).decode()


def profile_digest(profile: LayoutProfile) -> str:
    """Return the SHA-256 hex digest of the profile's canonical JSON."""
    return sha256_hex(canonical_json(profile).encode())
