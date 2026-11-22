"""Layout profile grammar version 1: the declared facts an export's file cannot settle."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from app.core.digests import UTF8_COMPACT, canonical_bytes, sha256_hex
from app.core.layout_profile.blocks import Blocks
from app.core.layout_profile.grammar_model import GrammarModel
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal, echo

MAX_COLUMNS = 4_096
MAX_SHEET_NAME_CHARS = 31
REPORTED_PROBLEM_LIMIT = 20
METRIC_CODE_CHARS = 50
UNIT_CHARS = 50
SERIES_LABEL_CHARS = 100
UNREAD_TEXTS = 100
UNREAD_TEXT_CHARS = 100

Encoding = Literal["utf-8", "utf-16", "cp1252", "latin-1"]
Delimiter = Literal["comma", "semicolon", "tab", "pipe"]
Units = Literal["none", "in_header", "row_below_header"]
ElapsedUnit = Literal["s", "min", "h", "d"]
UnreadReason = Literal["text", "comment", "other"]
TimestampFormat = Literal[
    "iso8601", "dd.mm.yyyy hh:mm:ss", "mm/dd/yyyy hh:mm:ss am/pm", "mm/dd/yyyy hh:mm"
]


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

    @field_validator("find")
    @classmethod
    def _trimmed(cls, find: tuple[str, ...]) -> tuple[str, ...]:
        padded = [index for index, cell in enumerate(find) if cell != cell.strip()]
        if padded:
            raise ValueError(f"header cells {padded} have surrounding whitespace")
        return find


class NumberFormat(GrammarModel):
    """The decimal separator and the extra missing markers of every read cell."""

    decimal: Literal[".", ","]
    missing: tuple[str, ...] = ()

    @field_validator("missing")
    @classmethod
    def _distinct_markers(cls, missing: tuple[str, ...]) -> tuple[str, ...]:
        if any(not marker or marker != marker.strip() for marker in missing):
            raise ValueError("a missing marker is blank or has surrounding whitespace")
        folded = Counter(marker.casefold() for marker in missing)
        if any(count > 1 for count in folded.values()):
            raise ValueError("missing markers repeat, ignoring case")
        return tuple(sorted(missing))


class Timestamp(GrammarModel):
    """An instant written in one enumerated format."""

    kind: Literal["timestamp"]
    format: TimestampFormat


class Elapsed(GrammarModel):
    """A number of elapsed seconds, minutes, hours or days."""

    kind: Literal["elapsed"]
    unit: ElapsedUnit


class ElapsedHms(GrammarModel):
    """Elapsed time written as hours, minutes and seconds, ``h:mm:ss``."""

    kind: Literal["elapsed_hms"]


class ElapsedDate(GrammarModel):
    """Elapsed time written as a date and time in ``format``, counted from ``epoch``'s midnight."""

    kind: Literal["elapsed_date"]
    epoch: date
    format: TimestampFormat


TimeEncoding = Annotated[
    Timestamp | Elapsed | ElapsedHms | ElapsedDate, Field(discriminator="kind")
]


class TimeColumn(GrammarModel):
    """A column of times in one declared encoding."""

    role: Literal["time"]
    time: TimeEncoding


class ValueColumn(GrammarModel):
    """A numeric column read against the time column at ``time_column``.

    ``series`` labels the series the column belongs to, where a file writes several side by
    side; the label need not appear in the header text.
    """

    role: Literal["value"]
    time_column: int = Field(ge=0)
    # Absent from the dump when undeclared, so a profile without labels keeps its digest.
    series: str | None = Field(
        default=None,
        min_length=1,
        max_length=SERIES_LABEL_CHARS,
        exclude_if=lambda series: series is None,
    )

    @field_validator("series")
    @classmethod
    def _trimmed(cls, series: str | None) -> str | None:
        if series is not None and series != series.strip():
            raise ValueError("the series label has surrounding whitespace")
        return series


class IdentifierColumn(GrammarModel):
    """A column that holds one value in the whole file."""

    role: Literal["identifier"]


class SeriesKeyColumn(GrammarModel):
    """A column whose value names the series a row belongs to."""

    role: Literal["series_key"]


class TagColumn(GrammarModel):
    """In a long table, the column that names each row's channel."""

    role: Literal["tag"]


class UnitColumn(GrammarModel):
    """In a long table, the column that holds each row's unit."""

    role: Literal["unit"]


class SampleCodeColumn(GrammarModel):
    """In a samples table, the column that names each row's sample."""

    role: Literal["sample_code"]


class AnalyteColumn(GrammarModel):
    """In a samples table, a numeric column of one metric, with the unit the file omits."""

    role: Literal["analyte"]
    metric: str = Field(min_length=1, max_length=METRIC_CODE_CHARS)
    unit: str | None = Field(default=None, min_length=1, max_length=UNIT_CHARS)

    @field_validator("metric", "unit")
    @classmethod
    def _trimmed(cls, text: str | None) -> str | None:
        if text is not None and text != text.strip():
            raise ValueError("has surrounding whitespace")
        return text


class UnreadColumn(GrammarModel):
    """A column that cannot be read as numbers, with the reason."""

    role: Literal["unread"]
    reason: UnreadReason


Column = Annotated[
    TimeColumn
    | ValueColumn
    | IdentifierColumn
    | SeriesKeyColumn
    | TagColumn
    | UnitColumn
    | SampleCodeColumn
    | AnalyteColumn
    | UnreadColumn,
    Field(discriminator="role"),
]
MeasuredColumn = TimeColumn | ValueColumn | AnalyteColumn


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
    """The data rows left unread: those whose trimmed cell at ``column`` is one of ``texts``.

    ``column`` is a position in ``columns``; a text matches only exactly, case included.
    """

    column: int = Field(ge=0)
    texts: tuple[Annotated[str, Field(min_length=1, max_length=UNREAD_TEXT_CHARS)], ...] = Field(
        min_length=1, max_length=UNREAD_TEXTS
    )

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
        """Return whether a cell's text, trimmed, is one of the listed texts."""
        return text.strip() in self.texts


@dataclass(frozen=True)
class Selection:
    """The cells a reading of some series leaves unread, so that no cell rule applies to them.

    Attributes:
        unread: The positions unread in every row: under series labels, the time and value
            columns of the series left out.
        key: The series key's position, when the reading picks its rows by their key.
        series: The series keys whose rows are read.
        elsewhere: The positions unread in a row of any other key: all but its key,
            identifier and ``unread_rows`` cells, which every row's reading checks.
    """

    unread: frozenset[int] = frozenset()
    key: int | None = None
    series: frozenset[str] = frozenset()
    elsewhere: frozenset[int] = frozenset()

    def outside(self, key: str) -> frozenset[int]:
        """Return the positions unread in a row whose trimmed series key is ``key``."""
        return self.unread if key in self.series else self.elsewhere


class LayoutProfile(GrammarModel):
    """A closed, frozen description of one export's layout.

    ``columns[i]`` is the role of ``header.find[i]``; a value column's ``time_column``
    is the position of its time column in that list.
    """

    grammar_version: int = Field(ge=1, le=1)
    container: Container
    header: Header
    units: Units
    number: NumberFormat
    columns: tuple[Column, ...]
    shape: Literal["wide", "long"]
    series: Series | None = None
    # Absent from the dump when undeclared, so a profile without it keeps its digest.
    unread_rows: UnreadRows | None = Field(default=None, exclude_if=lambda rule: rule is None)
    blocks: Blocks | None = Field(default=None, exclude_if=lambda rule: rule is None)
    target: Literal["timeseries", "samples"]

    def read_header(self) -> tuple[str, ...]:
        """Return the header of the table a reading finds: its block's own, or ``header.find``."""
        select = None if self.series is None else self.series.select
        block = None if self.blocks is None else self.blocks.chosen(select)
        return self.header.find if block is None or block.header is None else block.header

    def positions(self, role: str) -> list[int]:
        """Return the header positions of the columns with ``role``."""
        return [index for index, column in enumerate(self.columns) if column.role == role]

    def labels(self) -> dict[int, str]:
        """Return each labelled value column's position and its series label."""
        return {
            index: column.series
            for index, column in enumerate(self.columns)
            if isinstance(column, ValueColumn) and column.series is not None
        }

    def outside_selection(self) -> Selection:
        """Return the cells the selected series does not read.

        A profile that selects no series reads every cell.
        """
        return Selection() if self.series is None else self.outside_series({self.series.select})

    def outside_series(self, series: Collection[str]) -> Selection:
        """Return the cells no series in ``series`` reads.

        Under value column labels, these are the value columns of other series and the time
        columns none of their value columns reads. Under a series key, they are the cells of
        the rows of other series, but their key, identifier and ``unread_rows`` cells. Any
        other profile reads every cell.
        """
        key = next(iter(self.positions("series_key")), None)
        if key is not None:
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

    @model_validator(mode="after")
    def _roles_fit(self) -> Self:
        find = self.header.find
        if len(self.columns) != len(find):
            raise ValueError(
                f"columns gives {len(self.columns)} roles for {len(find)} header cells"
            )
        if self.unread_rows is not None and self.unread_rows.column >= len(find):
            raise ValueError(
                f"unread_rows names column {self.unread_rows.column} of {len(find)} header cells"
            )
        times = set(self.positions("time"))
        values = self.positions("value")
        if not times:
            raise ValueError("no column has the time role")
        frames = {c.time.kind == "timestamp" for c in self.columns if isinstance(c, TimeColumn)}
        if len(frames) > 1:
            raise ValueError("time columns mix timestamps and elapsed time, which share no zero")
        for index in values:
            column = self.columns[index]
            if isinstance(column, ValueColumn) and column.time_column not in times:
                raise ValueError(f"value column {index} names column {column.time_column}: no time")
        blank = [i for i, cell in enumerate(find) if not cell and self.columns[i].role != "unread"]
        if blank:
            raise ValueError(f"blank header cells {blank} are not unread")
        if len(self.positions("series_key")) > 1:
            raise ValueError("more than one column has the series_key role")
        if self.blocks is not None:
            self.blocks.fit(self)
        labels = self.labels()
        if labels:
            self._labels_fit(values, labels)
        elif self.series is not None and not self.positions("series_key") and not self.blocks:
            raise ValueError(
                "series selects a value but no column has the series_key role or a series label"
            )
        if self.target == "samples":
            self._samples_fit(times, values)
        elif self.positions("sample_code") or self.positions("analyte"):
            raise ValueError("only a samples target has sample_code or analyte columns")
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

    def _wide_fits(self, values: list[int]) -> None:
        if not values:
            raise ValueError("a wide table has no value column")
        if self.positions("tag") or self.positions("unit"):
            raise ValueError("a wide table has no tag or unit column")
        labels = self.labels()
        names = Counter((labels.get(index), self.header.find[index]) for index in values)
        repeated = sorted(name for (_, name), count in names.items() if count > 1)
        if repeated:
            raise ValueError(f"value columns of one series repeat the header text {repeated}")

    def _samples_fit(self, times: set[int], values: list[int]) -> None:
        if self.shape != "wide":
            raise ValueError("a samples table is wide")
        if len(times) != 1 or len(self.positions("sample_code")) != 1:
            raise ValueError("a samples table has exactly one time and one sample_code column")
        if values or self.positions("tag") or self.positions("unit"):
            raise ValueError("a samples table reads analyte columns, not value, tag or unit ones")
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
    """Return the profile a JSON document declares.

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
    """Return the profile read for the one series ``select`` names.

    Raises:
        ValidationError: When no value column declares ``select`` as its label.
    """
    return LayoutProfile.model_validate({**profile.model_dump(), "series": {"select": select}})


def require_splittable(profile: LayoutProfile) -> None:
    """Refuse a profile a split cannot divide: one that selects a series, or names none.

    Raises:
        LayoutRefusal: ``layout_profile_invalid`` when the profile does not target
            timeseries, selects a series, or has no series key, series labels or blocks.
    """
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
