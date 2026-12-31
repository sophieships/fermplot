"""Labels that separate runs or identify non-sample rows."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from app.core.layout_profile.column_names import (
    CORRECTED,
    INSTRUMENT,
    SAMPLE_NAME,
    UNIT_NAME,
    possible_key,
)
from app.core.layout_profile.columns import (
    UNREAD_TEXT_CHARS,
    UNREAD_TEXTS,
    TimeEncoding,
    Timestamp,
    UnreadColumn,
)
from app.core.layout_profile.draft_rows import too_many_labels
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.proposal import Cell, Option, Question
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import Cells

_REJECTED = re.compile(
    r"^(?:rejected|invalid|rejet[ée]e?|verworfen|ungültig|repeat(?:ed)? injection"
    r"|fail(?:ed)?|excluded)\b",
    re.I,
)
_REFERENCE = re.compile(
    r"^(?:blank|standard|control|std|negative control|positive control|qc|calibrator"
    r"|solvent blank|media blank)(?:[ _-]*\d+)?$",
    re.I,
)


def _disposition(text: str) -> str | None:
    if _REFERENCE.match(text):
        return "reference"
    if _REJECTED.match(text):
        return "rejected"
    return None


def _clock_fields(clocks: Mapping[int, TimeEncoding]) -> list[int]:
    return [
        *clocks,
        *(
            clock.clock_column
            for clock in clocks.values()
            if isinstance(clock, Timestamp) and clock.clock_column is not None
        ),
    ]


class Labels:
    def __init__(
        self,
        sheet: Sheet,
        fields: dict[str, Any],
        filled: list[Cells],
        ignored: Collection[int],
        tag: int | None,
        clocks: Mapping[int, TimeEncoding],
    ) -> None:
        self.columns: list[int] = []
        self.repeated: set[int] = set()
        self.defaults: list[Question] = []
        self.references: set[int] = set()
        self.excluded: set[int] = set()
        self.question: Question | None = None
        if sheet.records or sheet.sections or sheet.across is not None:
            return
        for p, h in enumerate(sheet.header):
            role = fields.get(f"columns.{p}", {})
            if p in ignored or role.get("reason") != "text" or not filled[p]:
                continue
            if INSTRUMENT.search(h) or CORRECTED.search(h) or h.casefold() == "event":
                continue
            if UNIT_NAME.fullmatch(h) and not possible_key(h, filled[p]):
                continue
            self.columns.append(p)
        if not self.columns:
            return
        evidence = []
        texts: dict[int, set[str]] = {}
        descriptions: dict[int, dict[str, str]] = {
            p: {}
            for p in self.columns
            if tag is not None
            and re.fullmatch(r"(?:tag[ _-]?)?(description|desc)", sheet.header[p], re.I)
        }
        sample: dict[int, dict[str, tuple[str, ...]]] = {
            p: {} for p in self.columns if SAMPLE_NAME.fullmatch(sheet.header[p])
        }
        timing = _clock_fields(clocks)
        for i, row in sheet.all_rows():
            for p in self.columns:
                label = sheet.matched(i, row, p)
                kind = _disposition(label)
                if kind is None:
                    continue
                if kind == "reference":
                    self.references.add(i)
                self.excluded.add(i)
                words = texts.setdefault(p, set())
                words.add(label)
                if len(words) > UNREAD_TEXTS or len(label) > UNREAD_TEXT_CHARS:
                    raise too_many_labels()
                if len(evidence) < 5:
                    evidence.append(Cell(i + 1, p, label))
            if i in self.excluded:
                continue
            if tag is not None:
                for p in list(descriptions):
                    if descriptions[p].setdefault(row[tag], row[p]) != row[p] or (
                        not sheet.header[p].casefold().startswith("tag")
                        and row[tag].strip().casefold() not in row[p].casefold()
                    ):
                        del descriptions[p]
            if clocks and not any(row[p].strip() for p in clocks):
                continue
            instant = tuple(row[c].strip() for c in timing) if sample else ()
            for p, seen in sample.items():
                value = row[p].strip()
                if value and seen.setdefault(value, instant) != instant:
                    self.repeated.add(p)
                    path = f"columns.{p}"
                    fields[path] = {**fields[path], "repeated": True}
                if len(seen) > 65536:
                    raise too_many_labels()
        self.columns = [p for p in self.columns if p not in descriptions]
        if not texts:
            return
        rules: list[dict[str, Any]] = [
            {"column": p, "texts": sorted(words)} for p, words in texts.items()
        ]
        first, *also = rules
        if also:
            first["also"] = also
        controls = self.references == self.excluded
        reason = (
            "reference"
            if controls
            else "rejected"
            if not self.references
            else "reference or rejected"
        )
        options = [
            Option(
                "controls" if controls else "reject",
                f"Leave out {len(self.excluded)} {reason} rows",
                {"unread_rows": first},
            )
        ]
        if controls:
            options.append(
                Option(
                    "keep",
                    "These labels name experimental samples in this series",
                    {"unread_rows": None},
                )
            )
        self.question = Question("", "unread_rows", tuple(texts), tuple(options), tuple(evidence))


def changed_labels(layout: LayoutProfile, rows: Iterable[Sequence[str]]) -> bool:
    rules = layout.unread_rows.rules() if layout.unread_rows else ()
    columns = [
        p
        for p, c in enumerate(layout.columns)
        if isinstance(c, UnreadColumn)
        and c.reason in {"text", "constant"}
        or c.role in {"series_key", "identifier"}
    ]
    samples: dict[int, dict[str, tuple[str, ...]]] = {
        p: {}
        for p in columns
        if SAMPLE_NAME.fullmatch(layout.header.find[p])
        and isinstance(c := layout.columns[p], UnreadColumn)
        and c.reason == "text"
        and not c.repeated
    }
    clocks = _clock_fields({i: c.time for i, c in enumerate(layout.columns) if c.role == "time"})
    constants = {
        p
        for p in columns
        if isinstance(c := layout.columns[p], UnreadColumn) and c.reason == "constant"
    }
    first: dict[int, str] = {}
    if not columns:
        return False
    for cells in rows:
        if (
            layout.unread_rows
            and layout.unread_rows.reading is not None
            and layout.unread_rows.holds(cells[layout.unread_rows.column])
        ):
            continue
        for p in columns:
            value = cells[p].strip()
            if p in constants and value and first.setdefault(p, value) != value:
                return True
            if _disposition(value) is not None and not any(
                rule.column == p and rule.holds(value) for rule in rules
            ):
                return True
        if any(rule.holds(cells[rule.column]) for rule in rules):
            continue
        instant = tuple(cells[c].strip() for c in clocks) if samples else ()
        for p, seen in samples.items():
            value = cells[p].strip()
            if value and seen.setdefault(value, instant) != instant:
                return True
    return False
