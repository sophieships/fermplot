"""Identify repeated sample results by their source rows, before records are expanded."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import groupby

from app.core.assay_rows import ParsedAssayRow
from app.core.digests import UTF8_COMPACT, canonical_bytes, sha256_hex
from app.core.layout_profile.columns import TimeColumn, Timestamp
from app.core.layout_profile.container import Table
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.refusal import LayoutRefusal, echo
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.unread_rows import Omissions
from app.core.layout_profile.workbook import SheetTable
from app.core.layout_profile.workbook_cells import cell_text

_SAMPLE = re.compile(r"sample(?:[ _-]?(?:id|code|number|no\.?))?|sample[ _-]?#", re.I)
_LABEL = re.compile(
    r"(?:vessel|reactor|run|well|replicate|repeat|aliquot|injection|inj\.?)"
    r"(?:[ _-]?(?:id|number|no\.?|#))?",
    re.I,
)


def _number(text: str) -> str:
    return text.rstrip("0").rstrip(".") if re.fullmatch(r"[+-]?\d+\.\d+", text) else text


def _positions(names: Sequence[str], pattern: re.Pattern[str]) -> list[int]:
    return [p for p, name in enumerate(names) if pattern.fullmatch(name.split(" / ")[-1])]


@dataclass(frozen=True)
class SampleGroup:
    name: str
    rows: list[tuple[int, tuple[str, ...]]]
    values: Sequence[int]

    def candidates(self) -> list[int]:
        first: dict[tuple[str, ...], int] = {}
        for index, cells in self.rows:
            first.setdefault(tuple(_number(cells[p]) for p in self.values), index)
        return list(first.values())

    @property
    def signature(self) -> str:
        return sha256_hex(canonical_bytes(self.rows, UTF8_COMPACT))


def _groups(
    rows: Iterable[tuple[int, tuple[str, ...]]],
    names: Sequence[str],
    samples: list[int],
    times: Sequence[int],
    values: Sequence[int],
    keys: Sequence[int],
) -> Iterator[SampleGroup]:
    if len(samples) != 1 or not times or not values:
        return
    identity = sorted({*samples, *times, *keys, *_positions(names, _LABEL)})
    seen: dict[tuple[str, ...], list[tuple[int, tuple[str, ...]]]] = {}
    for index, cells in rows:
        if (
            not cells[samples[0]]
            or not all(cells[p] for p in times)
            or not any(cells[p] for p in values)
        ):
            continue
        key = tuple(_number(cells[p]) if p in times else cells[p] for p in identity)
        seen.setdefault(key, []).append((index, cells))
    for items in seen.values():
        if len(items) > 1:
            yield SampleGroup(items[0][1][samples[0]], items, values)


def row_questions(
    sheet: Sheet, times: Sequence[int], values: Sequence[int], tag: int | None
) -> Iterator[Question]:
    names = sheet.header
    samples = _positions(names, _SAMPLE)
    rows = (
        (i + 1, tuple(sheet.matched(i, cells, p) for p in range(len(names))))
        for i, cells in sheet.rows
    )
    for group in _groups(rows, names, samples, times, values, [] if tag is None else [tag]):
        choices = group.candidates()
        if len(choices) < 2:
            continue
        path = f"row_choices.{group.signature}"
        changed = [p for p in values if len({row[p] for _, row in group.rows}) > 1]
        options = []
        available = set(choices)
        for index, cells in group.rows:
            if index in available:
                detail = ", ".join(f"{echo(names[p])} {echo(cells[p])}" for p in changed[:4])
                options.append(Option(str(index), f"Row {index} · {detail}", {path: index}))
        first, cells = group.rows[0]
        evidence = tuple(Cell(first, p, cells[p]) for p in [*samples, *times])
        yield Question("", "sample_result", tuple(changed), tuple(options), evidence)


def review_rows(
    profile: LayoutProfile, table: Table | SheetTable, omissions: Omissions
) -> set[int]:
    names = profile.read_header()
    samples = profile.positions("sample_code") or _positions(names, _SAMPLE)
    if len(samples) != 1:
        return set()
    selected = profile.outside_selection()
    times = [p for p in profile.positions("time") if p not in selected.unread]
    for p in times.copy():
        column = profile.columns[p]
        if (
            isinstance(column, TimeColumn)
            and isinstance(column.time, Timestamp)
            and column.time.clock_column is not None
        ):
            times.append(column.time.clock_column)
    values = [
        p
        for p, c in enumerate(profile.columns)
        if c.role
        not in {
            "unread",
            "time",
            "identifier",
            "sample_code",
            "series_key",
            "tag",
            "aliquot",
            "injection",
            "repeat",
        }
        and p not in selected.unread
    ]
    keys = [
        p
        for p, c in enumerate(profile.columns)
        if c.role in {"series_key", "tag", "aliquot", "injection", "repeat", "identifier"}
    ]

    def rows() -> Iterator[tuple[int, tuple[str, ...]]]:
        for i, cells in table.rows(len(names), selected):
            if cells is None:
                continue
            row = tuple(cell_text(c).strip() for c in cells)
            rule = profile.unread_rows
            if rule is not None and rule.holds(row[rule.column]):
                continue
            if selected.key is not None and row[selected.key] not in selected.series:
                continue
            yield i + 1, row

    skip: set[int] = set()
    for group in _groups(rows(), names, samples, times, values, keys):
        choices = group.candidates()
        keep = choices[0] if len(choices) == 1 else profile.row_choices.get(group.signature)
        if keep is None or keep not in choices:
            raise LayoutRefusal(
                "sample_results_conflict",
                f"Rows {choices} disagree for sample {echo(group.name)}. Choose a row.",
                {"rows": choices, "sample": echo(group.name)},
            )
        for number, cells in group.rows:
            if number == keep:
                continue
            skip.add(number - 1)
            entry = " · ".join(f"{names[p]} {cells[p]}" for p in values)
            omissions.repeat(
                number,
                keep,
                group.name,
                entry,
                cells[times[0]],
                table.where(number - 1, samples[0]),
                len(choices) == 1,
            )
    return skip


def unique_assay_rows(
    rows: list[ParsedAssayRow],
    report: Omissions,
    original: dict[int, dict[str, str]],
) -> list[ParsedAssayRow]:
    """Compare all fields of a source row, including the reader's repeat labels."""
    first: dict[tuple[object, ...], tuple[int, list[ParsedAssayRow]]] = {}
    kept: list[ParsedAssayRow] = []
    for number, group in groupby(rows, key=lambda reading: reading.row_number):
        readings = list(group)
        sample = readings[0]
        time: object = sample.sample_ts_raw or sample.sample_time_hours
        if time is None:
            time = sample.measured_at
        text = original.get(number)
        key = (sample.sample_code, time, tuple((r.analyte, r.repeat_identity) for r in readings))
        previous, earlier = first.setdefault(key, (number, readings))
        if (
            time is None
            or previous == number
            or earlier != [replace(r, row_number=previous) for r in readings]
        ):
            kept.extend(readings)
            continue
        values = (
            " · ".join(f"{k} {v}" for k, v in text.items())
            if text is not None
            else " · ".join(f"{row.source_field} {row.value} {row.unit}" for row in readings)
        )
        report.repeat(number, previous, sample.sample_code, values, str(time), {}, True)
    return kept
