"""Assay reader for Roche Cedex Bio HT result exports (``fermplot_cedex_bio_ht_v1``)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from app.core.assay_rows import AssayRead, ParsedAssayRow
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.cells import CellRejected, read_value
from app.core.layout_profile.container import NUL, decode, nul_refusal, split_lines
from app.core.layout_profile.executor import MAX_RECORDS
from app.core.layout_profile.grammar import METRIC_CODE_CHARS
from app.core.layout_profile.refusal import (
    LAYOUT_IDENTIFIER_CHANGED,
    LAYOUT_SAMPLE_CODE_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.layout_profile.samples import SAMPLE_CODE_CHARS
from app.core.record_producers import implements
from app.core.source_interpretation import CURRENT_TIMESTAMP_POLICY, SourceInterpretation
from app.core.strict_timestamp import (
    SOURCE_INTERPRETATION_UNSUPPORTED,
    parse_iso,
    place_timestamp,
)

PARSER_VERSION = "fermplot_cedex_bio_ht_v1"
# The width of assay_results.method, which keeps the test code.
TEST_CODE_CHARS = 100
MAX_ANALYTES = 1_000

BIO_HT_TITLE_INVALID = "bio_ht_title_invalid"
BIO_HT_VERSION_UNSUPPORTED = "bio_ht_version_unsupported"
BIO_HT_FIELD_COUNT = "bio_ht_field_count"
BIO_HT_CODE_UNKNOWN = "bio_ht_code_unknown"
BIO_HT_ANALYTE_UNMAPPED = "bio_ht_analyte_unmapped"
BIO_HT_UNIT_MISSING = "bio_ht_unit_missing"
BIO_HT_DILUTION_INVALID = "bio_ht_dilution_invalid"

_TEST_CODE = re.compile(r"[^\s\x00-\x1f\x7f-\x9f]+")
_METRIC_CODE = re.compile(r"[^\x00-\x1f\x7f-\x9f]+")


def _test_code(text: str) -> str:
    if _TEST_CODE.fullmatch(text) is None:
        raise ValueError(f"test code {text!r} holds whitespace or a control character")
    return text


def _metric_code(text: str) -> str:
    if _METRIC_CODE.fullmatch(text) is None:
        raise ValueError(f"metric code {text!r} holds a control character")
    return text


TestCode = Annotated[
    str,
    StringConstraints(min_length=1, max_length=TEST_CODE_CHARS),
    AfterValidator(_test_code),
]
MetricCode = Annotated[
    str,
    StringConstraints(min_length=1, max_length=METRIC_CODE_CHARS),
    AfterValidator(_metric_code),
]


class CedexBioHtOptions(BaseModel):
    """The ``assay_reader`` form field that selects this reader.

    ``analytes`` maps each test code the file may hold to the metric code its results
    become, or to null for a test whose results are not read.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    reader: Literal["cedex_bio_ht"]
    analytes: dict[TestCode, MetricCode | None] = Field(min_length=1, max_length=MAX_ANALYTES)


def bio_ht_interpretation(options: CedexBioHtOptions, timezone: str | None) -> SourceInterpretation:
    """Return the interpretation of an assay upload read as a Cedex Bio HT export."""
    return SourceInterpretation(
        kind="assay",
        timezone=timezone,
        timestamp_policy=CURRENT_TIMESTAMP_POLICY,
        parser_version=PARSER_VERSION,
        options=canonical_bytes(options.model_dump(mode="json"), UTF8_COMPACT).decode(),
    )


@dataclass(frozen=True)
class _Layout:
    fields: tuple[str, ...]
    sample: int
    test: int
    role: int
    unit: int
    flag: int
    result: int
    status: int
    blank: tuple[int, ...] = ()
    batch: int | None = None
    preparation: int | None = None
    dilution: int | None = None


_TITLE = (
    "row type",
    "processing time",
    "file marker",
    "file format",
    "field 5",
    "field 6",
    "instrument",
    "serial number",
    "software version",
    "analyst",
)
_TITLE_MARKERS = {0: "0", 2: "#ARC-FILE#", 3: "1.1a", 6: "CEDEX BIO HT"}
_VERSION = 8
_TIME = 1
_V5 = _Layout(
    fields=(
        "row type",
        "measurement time",
        "test code",
        "field 4",
        "field 5",
        "sample identifier",
        "sample role",
        "unit",
        "flag",
        "result",
        "field 11",
        "field 12",
    ),
    test=2,
    blank=(3, 4),
    sample=5,
    role=6,
    unit=7,
    flag=8,
    result=9,
    status=11,
)
_V6 = _Layout(
    fields=(
        "row type",
        "measurement time",
        "sample identifier",
        "batch identifier",
        "sample role",
        "field 6",
        "test code",
        "dilution",
        "unit",
        "flag",
        "result",
        "field 12",
        "field 13",
    ),
    sample=2,
    batch=3,
    role=4,
    preparation=5,
    test=6,
    dilution=7,
    unit=8,
    flag=9,
    result=10,
    status=12,
)
SOFTWARE_VERSIONS = {
    "5.0.0.1206 (1206.0)": _V5,
    "6.0.0.1905 (1905)": _V6,
    "7.0.0.2410 (2410)": _V6,
}
_FLAGS = frozenset({"", "< TEST RNG", "> TEST RNG", "v", "c", "p"})
_DILUTION = re.compile(r"1/[1-9][0-9]{0,5}", re.ASCII)


def _refusal(
    code: str,
    rule: str,
    index: int,
    fields: tuple[str, ...],
    position: int,
    text: str,
    **extra: object,
) -> LayoutRefusal:
    name = fields[position]
    return cell_refusal(
        code,
        rule,
        row_index=index,
        column=name,
        column_position=position,
        field=name,
        text=text,
        cell=None,
        **extra,
    )


def _unsupported(interpretation: SourceInterpretation) -> LayoutRefusal:
    return LayoutRefusal(
        SOURCE_INTERPRETATION_UNSUPPORTED,
        "Stored source interpretation requires unavailable parser profile "
        f"{interpretation.parser_version!r}/{interpretation.timestamp_policy!r}",
        {
            "parser_version": interpretation.parser_version,
            "timestamp_policy": interpretation.timestamp_policy,
        },
    )


def _layout(lines: list[str]) -> _Layout:
    cells = lines[0].split("\t") if lines else [""]
    padded = cells + [""] * (len(_TITLE) - len(cells))
    for position, marker in _TITLE_MARKERS.items():
        if padded[position].strip() != marker:
            raise _refusal(
                BIO_HT_TITLE_INVALID,
                f"is not {marker!r}, so the file is not a Cedex Bio HT export",
                0,
                _TITLE,
                position,
                padded[position],
                expected=marker,
            )
    _check_width(cells, 0, len(_TITLE))
    version = cells[_VERSION].strip()
    layout = SOFTWARE_VERSIONS.get(version)
    if layout is None:
        raise _refusal(
            BIO_HT_VERSION_UNSUPPORTED,
            "is not a software version this reader supports",
            0,
            _TITLE,
            _VERSION,
            version,
            supported=sorted(SOFTWARE_VERSIONS),
        )
    return layout


def _check_width(cells: list[str], index: int, width: int) -> None:
    if len(cells) < width or any(cell.strip() for cell in cells[width:]):
        raise LayoutRefusal(
            BIO_HT_FIELD_COUNT,
            f"Row {index + 1} has {len(cells)} fields, not {width} and empty padding",
            {"row": index + 1, "row_index": index, "fields": len(cells), "expected": width},
        )


class _Read:
    """One pass over the result rows of a file whose title row named its layout."""

    def __init__(self, layout: _Layout, options: CedexBioHtOptions, zone: str | None) -> None:
        self.layout = layout
        self.analytes = options.analytes
        self.zone = zone
        self.batch: tuple[str, int] | None = None
        self.rows: list[ParsedAssayRow] = []

    def refuse(
        self, code: str, rule: str, index: int, position: int, text: str, **extra: object
    ) -> LayoutRefusal:
        return _refusal(code, rule, index, self.layout.fields, position, text, **extra)

    def coded(self, cells: list[str], index: int, position: int, known: str) -> None:
        if cells[position].strip() != known:
            raise self.refuse(
                BIO_HT_CODE_UNKNOWN,
                "is not a code this reader knows",
                index,
                position,
                cells[position],
                expected=known,
            )

    def row(self, index: int, cells: list[str]) -> None:
        layout = self.layout
        self.coded(cells, index, 0, "40")
        _check_width(cells, index, len(layout.fields))
        self.coded(cells, index, layout.role, "SAM")
        self.coded(cells, index, layout.status, "R")
        for position in layout.blank:
            self.coded(cells, index, position, "")
        flag = cells[layout.flag].strip()
        if flag not in _FLAGS:
            raise self.refuse(
                BIO_HT_CODE_UNKNOWN, "is not a flag this reader knows", index, layout.flag, flag
            )
        dilution = self.ratio(index, cells, layout.dilution)
        preparation = self.ratio(index, cells, layout.preparation)
        if layout.batch is not None:
            self.check_batch(index, layout.batch, cells[layout.batch].strip())
        test = cells[layout.test].strip()
        if test not in self.analytes:
            raise self.refuse(
                BIO_HT_ANALYTE_UNMAPPED,
                "is not in the reader's analyte map",
                index,
                layout.test,
                test,
            )
        metric = self.analytes[test]
        if metric is None:
            return
        code = self.sample_code(index, cells)
        if len(self.rows) >= MAX_RECORDS:
            raise bound_refusal("records", MAX_RECORDS, len(self.rows) + 1, row=index + 1)
        self.rows.append(self.result(index, cells, code, test, metric, flag, dilution, preparation))

    def result(
        self,
        index: int,
        cells: list[str],
        code: str,
        test: str,
        metric: str,
        flag: str,
        dilution: str | None,
        preparation: str | None,
    ) -> ParsedAssayRow:
        layout = self.layout
        raw = cells[_TIME].strip()
        name = layout.fields[_TIME]
        when = place_timestamp(
            parse_iso(raw, row_number=index + 1, column_name=name),
            self.zone,
            raw=raw,
            row_number=index + 1,
            column_name=name,
        )
        try:
            value = read_value(cells[layout.result], ".")
        except CellRejected as exc:
            raise self.refuse(
                exc.code, exc.rule, index, layout.result, cells[layout.result]
            ) from exc
        unit = cells[layout.unit].strip()
        if not unit:
            raise self.refuse(
                BIO_HT_UNIT_MISSING,
                "is blank, and the reader assumes no unit",
                index,
                layout.unit,
                cells[layout.unit],
            )
        return ParsedAssayRow(
            row_number=index + 1,
            sample_code=code,
            analyte=metric,
            value=value,
            unit=unit,
            method=test,
            preparation=preparation,
            dilution_factor=None if dilution is None else float(dilution[2:]),
            quality="suspect" if flag else "good",
            deviation_note=f"Cedex Bio HT flag {flag!r}" if flag else None,
            source_field=layout.fields[layout.result],
            measured_at=when.utc,
        )

    def sample_code(self, index: int, cells: list[str]) -> str:
        position = self.layout.sample
        code = cells[position].strip()
        if not code:
            raise self.refuse(
                LAYOUT_SAMPLE_CODE_MISSING,
                "is blank, so the row names no sample",
                index,
                position,
                cells[position],
            )
        if len(code) > SAMPLE_CODE_CHARS:
            raise bound_refusal(
                "sample_code_chars",
                SAMPLE_CODE_CHARS,
                len(code),
                row=index + 1,
                column=self.layout.fields[position],
                column_position=position,
                value=echo(code),
            )
        return code

    def check_batch(self, index: int, position: int, batch: str) -> None:
        if self.batch is None:
            self.batch = (batch, index + 1)
        elif batch != self.batch[0]:
            raise self.refuse(
                LAYOUT_IDENTIFIER_CHANGED,
                f"differs from {self.batch[0]!r} in "
                f"row {self.batch[1]}, and the reader reads one batch",
                index,
                position,
                batch,
                first_value=echo(self.batch[0]),
                first_row=self.batch[1],
            )

    def ratio(self, index: int, cells: list[str], position: int | None) -> str | None:
        if position is None:
            return None
        text = cells[position].strip()
        if text and _DILUTION.fullmatch(text) is None:
            raise self.refuse(
                BIO_HT_DILUTION_INVALID,
                "is not a dilution written as 1/N",
                index,
                position,
                cells[position],
            )
        return text or None


class CedexBioHtReader:
    """Read a Cedex Bio HT result export under the analyte map its interpretation holds."""

    parser_version = PARSER_VERSION
    timestamp_policy = CURRENT_TIMESTAMP_POLICY

    @classmethod
    def read(cls, data: bytes, interpretation: SourceInterpretation) -> AssayRead:
        """Read every result row, one assay row per result whose test code maps to a metric.

        The file states no draw time, so no row carries a sample time; each keeps the
        instant its result was measured.

        Raises:
            LayoutRefusal: ``source_interpretation_unsupported`` when the stored
                interpretation is not one this reader reproduces, or the code of the
                first rule the file breaks.
        """
        if not implements(cls, interpretation):
            raise _unsupported(interpretation)
        try:
            options = CedexBioHtOptions.model_validate_json(interpretation.options or "")
        except ValidationError as exc:
            raise _unsupported(interpretation) from exc
        lines = split_lines(decode(data, "utf-8"))
        if any(NUL in line for line in lines):
            refusal = nul_refusal(((i, line.split("\t")) for i, line in enumerate(lines)), ())
            if refusal is not None:
                raise refusal
        layout = _layout(lines)
        read = _Read(layout, options, interpretation.timezone)
        for index, line in enumerate(lines[1:], start=1):
            if line.strip():
                read.row(index, line.split("\t"))
        return AssayRead(columns=layout.fields, rows=read.rows)
