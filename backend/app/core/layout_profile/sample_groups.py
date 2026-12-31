"""Identify repeated sample results by their source rows, before records are expanded."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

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
from app.core.layout_profile.workbook_cells import Cell as SourceCell
from app.core.layout_profile.workbook_cells import cell_text

_SAMPLE = re.compile(r"sample(?:[ _-]?(?:id|name|code|number|no\.?))?|sample[ _-]?#", re.I)
_LABEL = re.compile(
    r"(?:vessel|reactor|tank|run|well|replicate|repeat|aliquot|injection|inj\.?)"
    r"(?:[ _-]?(?:id|number|no\.?|#))?",
    re.I,
)


def sample_column(name: str) -> bool:
    return _SAMPLE.fullmatch(name.split(" / ")[-1]) is not None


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
            first.setdefault(cells, index)
        return list(first.values())

    @property
    def signature(self) -> str:
        return sha256_hex(canonical_bytes([self.rows, self.values], UTF8_COMPACT))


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
        if len(items) < 2:
            continue
        overlaps: dict[tuple[int, ...], list[int]] = {}
        for p in values:
            present = tuple(i for i, (_, row) in enumerate(items) if row[p])
            if len(present) > 1:
                overlaps.setdefault(present, []).append(p)
        for indices, positions in overlaps.items():
            yield SampleGroup(items[0][1][samples[0]], [items[i] for i in indices], positions)


def row_questions(
    sheet: Sheet,
    times: Sequence[int],
    values: Sequence[int],
    tag: int | None,
    questions: Sequence[Question],
) -> Iterator[Question]:
    samples = _positions(sheet.header, _SAMPLE)
    if len(samples) != 1:
        return
    shape = next((q for q in questions if q.kind == "shape"), None)
    series = next((q for q in questions if q.kind == "series"), None)
    shapes = [(None, tag, values)] if shape is None else []
    if shape is not None:
        for option in shape.options:
            if option.id == "wide":
                shapes.append(("wide", None, values))
            elif option.sets:
                label, value = map(int, option.id.split(":"))
                shapes.append((option.id, label, [value]))
    keys: set[int | None] = {None}
    if series is not None:
        keys = {
            None if option.id == "none" else int(option.id.split(":")[0])
            for option in series.options
            if option.sets
        }
    for shape_id, label, positions in shapes:
        for key in sorted(keys, key=lambda p: -1 if p is None else p):
            group_keys = [p for p in (key, label) if p is not None]
            measured = [p for p in positions if p not in group_keys]
            yield from _questions(
                sheet, samples, times, measured, group_keys, shape_id, series, key
            )


def _questions(
    sheet: Sheet,
    samples: list[int],
    times: Sequence[int],
    values: Sequence[int],
    keys: Sequence[int],
    shape: str | None,
    series: Question | None,
    key: int | None,
) -> Iterator[Question]:
    names = sheet.header
    rows = (
        (i + 1, tuple(sheet.matched(i, cells, p) for p in range(len(names))))
        for i, cells in sheet.all_rows()
    )
    for group in _groups(rows, names, samples, times, values, keys):
        choices = group.candidates()
        if len(choices) < 2:
            continue
        path = f"row_choices.{group.signature}"
        changed = [p for p in range(len(names)) if len({row[p] for _, row in group.rows}) > 1]
        options = []
        available = set(choices)
        for index, cells in group.rows:
            if index in available:
                detail = ", ".join(f"{echo(names[p])} {echo(cells[p])}" for p in changed[:4])
                options.append(Option(str(index), f"Row {index} · {detail}", {path: index}))
        first, cells = group.rows[0]
        evidence = tuple(Cell(first, p, cells[p]) for p in [*samples, *times])
        requires = {} if shape is None else {"shape": shape}
        if series is not None:
            requires["series"] = "none" if key is None else f"{key}:{cells[key]}"
        yield Question(
            "", "sample_result", tuple(changed), tuple(options), evidence, requires=requires or None
        )


@dataclass
class ReviewedRows:
    skipped: dict[int, set[int]]
    results: list[int]

    def exclude(self, index: int, cells: list[str] | list[SourceCell]) -> bool:
        if index not in self.skipped:
            return False
        for position in self.skipped[index]:
            cells[position] = ""
        return not any(cell_text(cells[p]).strip() for p in self.results)


def review_rows(
    profile: LayoutProfile, table: Table | SheetTable, omissions: Omissions
) -> ReviewedRows:
    names = profile.read_header()
    samples = profile.positions("sample_code") or _positions(names, _SAMPLE)
    if len(samples) != 1:
        return ReviewedRows({}, [])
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
        if c.role in {"value", "analyte"} and p not in selected.unread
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

    skip: dict[int, set[int]] = {}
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
            skip.setdefault(number - 1, set()).update(group.values)
            entry = " · ".join(
                f"{name} {cells[p]}"
                for p, name in enumerate(names)
                if p in group.values or p not in values and cells[p]
            )
            omissions.repeat(
                number,
                keep,
                group.name,
                entry,
                cells[times[0]],
                table.where(number - 1, samples[0]),
                len(choices) == 1,
            )
    return ReviewedRows(skip, values)


def unique_assay_rows(
    rows: list[ParsedAssayRow],
    report: Omissions,
    original: dict[int, dict[str, str]],
) -> list[ParsedAssayRow]:
    """Compare all fields of a source row, including the reader's repeat labels."""
    first: dict[tuple[tuple[str, str], ...], int] = {}
    kept: list[ParsedAssayRow] = []
    for reading in rows:
        number = reading.row_number
        time: object = reading.sample_ts_raw or reading.sample_time_hours
        if time is None:
            time = reading.measured_at
        text = original.get(number)
        if time is None or text is None:
            kept.append(reading)
            continue
        previous = first.setdefault(tuple(text.items()), number)
        if previous == number:
            kept.append(reading)
            continue
        values = " · ".join(f"{k} {v}" for k, v in text.items())
        report.repeat(number, previous, reading.sample_code, values, str(time), {}, True)
    return kept
