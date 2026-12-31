"""The data rows a layout profile's ``unread_rows`` leaves unread in one pass over a file."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from app.core.elapsed import elapsed_hours
from app.core.layout_profile.cells import When, moment
from app.core.layout_profile.grammar import MAX_COLUMNS, UNREAD_TEXTS, UnreadRows
from app.core.layout_profile.refusal import (
    ECHO_CHARS,
    LAYOUT_CELL_ERROR,
    LAYOUT_FORMULA_UNCACHED,
    LAYOUT_UNREAD_TEXT_ABSENT,
    LayoutRefusal,
    echo,
)
from app.core.layout_profile.workbook_cells import Cell, cell_text
from app.core.parse_refusal_codes import CLOCK_RESTART
from app.core.strict_timestamp import ParsedTimestamp

SHOWN_ROWS = UNREAD_TEXTS
SHOWN_ROOM = MAX_COLUMNS * (ECHO_CHARS + 1)


class Unread:
    """The one-based rows left unread so far, and the listed texts that labelled them.

    ``shown`` holds the first ``SHOWN_ROWS`` with their cells as ``show`` gives them, each
    cut as an inspection's sample cuts it, and stops at the first row whose cells, at one
    more character each, would take them past ``SHOWN_ROOM``: one full row of the widest
    table always fits.
    """

    def __init__(
        self,
        rule: UnreadRows | None,
        find: Sequence[str],
        show: Callable[[int, Sequence[Cell]], list[str]],
    ) -> None:
        self.rule = rule
        self.find = find
        self.show = show
        self.rows: list[int] = []
        self.shown: list[dict[str, object]] = []
        self.room = SHOWN_ROOM
        self.found: set[str] = set()

    def holds(self, index: int, cells: Sequence[Cell]) -> bool:
        """Return whether the row is unread, noting its row and its text when it is."""
        if self.rule is None:
            return False
        text = cell_text(cells[self.rule.column]).strip()
        if not self.rule.holds(text):
            return False
        self.rows.append(index + 1)
        if len(self.shown) < SHOWN_ROWS and self.room >= 0:
            cut = [echo(cell) for cell in self.show(index, cells)]
            self.room -= sum(len(cell) + 1 for cell in cut)
            if self.room >= 0:
                self.shown.append({"row": index + 1, "cells": cut})
        self.found.add(text)
        return True

    def require_texts(self) -> None:
        """Refuse a listed text that no data row held in its column.

        Raises:
            LayoutRefusal: ``layout_unread_text_absent`` naming the column and the first
                such text.
        """
        if self.rule is None:
            return
        absent = [text for text in self.rule.texts if text not in self.found]
        if absent:
            position = self.rule.column
            column, text = echo(self.find[position]), echo(absent[0])
            raise LayoutRefusal(
                LAYOUT_UNREAD_TEXT_ABSENT,
                f"No data row holds {text!r} in column {column!r}, a text unread_rows lists",
                {"column": column, "column_position": position, "text": text},
            )


class Omissions:
    """Group lost readings without truncating their evidence or inventing timestamps."""

    def __init__(self) -> None:
        self.groups: dict[tuple[str, str], dict[str, Any]] = {}
        self.first: LayoutRefusal | None = None
        self.lost_rows = 0
        self.kept_rows = 0
        self.count = 0
        self.offset: int | None = None
        self.channels: set[str] = set()
        self.invalid_values = 0
        self.numeric: set[str] = set()
        self.reported: set[str] = set()
        self.previous: dict[object, tuple[int, str, When]] = {}
        self.pending: dict[object, set[str]] = {}
        self.intervals: dict[str, list[tuple[When, When]]] = {}
        self.unbounded: set[str] = set()
        self.common: dict[tuple[str, str], Counter[tuple[str, str]]] = {}
        self.ends: dict[tuple[str, str, str], dict[str, Any]] = {}

    def missing_time(self, channel: str, clock: object) -> None:
        self.channels.add(channel)
        self.pending.setdefault(clock, set()).add(channel)

    def advance(
        self,
        index: int,
        position: int,
        text: str,
        when: When,
        tag: str | None,
        field: str,
        refuse: Callable[..., LayoutRefusal],
    ) -> None:
        clock = position if tag is None else (position, tag)
        prior = self.previous.get(clock)
        self.previous[clock] = index, text, when
        previous = prior[2] if prior is not None else None
        if prior is not None and moment(when) < moment(prior[2]):
            previous_index, previous_text, _ = prior
            raise refuse(
                CLOCK_RESTART,
                f"is earlier than {echo(previous_text)!r} in row {previous_index + 1}",
                index,
                position,
                text,
                field,
                previous_row=previous_index + 1,
                previous_value=echo(previous_text),
                **({"tag": echo(tag)} if tag is not None else {}),
            )
        if self.offset is not None:
            return
        for channel in self.pending.pop(clock, ()):
            if previous is None or moment(previous) == moment(when):
                self.unbounded.add(channel)
            else:
                self.intervals.setdefault(channel, []).append((previous, when))

    def gaps(self, origin: datetime | None) -> dict[str, list[tuple[float, float]]]:
        def hour(when: When) -> float:
            if isinstance(when, ParsedTimestamp):
                assert origin is not None
                return elapsed_hours(when.utc, origin)
            return when

        open_ended = self.unbounded.union(*self.pending.values())
        return {
            name: [(hour(a), hour(b)) for a, b in bounds]
            for name, bounds in self.intervals.items()
            if name not in open_ended
        }

    def _group(self, category: str, reason: str, where: dict[str, str]) -> dict[str, Any]:
        return self.groups.setdefault(
            (category, reason),
            {
                "code": category,
                "reason": reason,
                "sheet": where.get("sheet"),
                "count": 0,
                "items": [],
            },
        )

    def add(
        self,
        error: LayoutRefusal,
        channel: str,
        text: str,
        position: int,
        where: dict[str, str],
        time_text: str,
    ) -> None:
        if self.first is None:
            self.first = error
        self.count += 1
        context = error.context
        key = error.code, str(context["rule"])
        self.channels.add(channel)
        group = self._group(error.code, str(context["rule"]), where)
        row = context["row"]
        group["count"] += 1
        if self.offset is not None:
            counts = self.common.setdefault(key, Counter())
            marker = channel, text
            if marker in counts or len(counts) < 128:
                counts[marker] += 1
            if not self.offset < group["count"] <= self.offset + 50:
                return
        cell = where.get("cell", f"R{row}C{position + 1}")
        if self.offset is None:
            end_key = (*key, channel)
            last = self.ends.get(end_key)
            if (
                last is not None
                and row == last.get("end_row", last["row"]) + 1
                and text == last["text"]
            ):
                last["end_row"] = row
                if time_text != last["time_text"] or "times" in last:
                    if "times" not in last:
                        last["times"] = [last["time_text"]] * (row - last["row"])
                    last["times"].append(time_text)
                return
        item: dict[str, Any] = {
            "row": row,
            "cell": cell,
            "channel": channel,
            "text": text,
            "time_text": time_text,
        }
        group["items"].append(item)
        if self.offset is None:
            self.ends[(*key, channel)] = item

    @staticmethod
    def fault(
        refuse: Callable[..., LayoutRefusal], index: int, position: int, text: str, field: str
    ) -> LayoutRefusal:
        if text.startswith("="):
            return refuse(
                LAYOUT_FORMULA_UNCACHED,
                "is a formula with no cached value",
                index,
                position,
                text,
                field,
            )
        return refuse(LAYOUT_CELL_ERROR, "is an Excel error", index, position, text, field)

    def repeat(
        self,
        row: int,
        kept: int,
        sample: str,
        text: str,
        time_text: str,
        where: dict[str, str],
        same: bool,
    ) -> None:
        code = "duplicate_sample" if same else "sample_choice"
        reason = "Repeated sample" if same else "Conflicting sample results"
        group = self._group(code, reason, where)
        group["count"] += 1
        if self.offset is not None:
            self.common.setdefault((code, reason), Counter())
            if not self.offset < group["count"] <= self.offset + 50:
                return
        group["items"].append(
            {
                "row": row,
                "cell": f"Row {row}",
                "channel": sample,
                "text": text,
                "time_text": time_text,
                "note": f"same as row {kept}" if same else f"chose row {kept}",
            }
        )

    def require_majority(self) -> None:
        if self.first is not None and self.lost_rows >= self.kept_rows:
            error = self.first
            raise LayoutRefusal(
                error.code,
                f"{error}. At least half the rows with readings could not be read. "
                "Check the time and value columns.",
                {**error.context, "rows_lost": self.lost_rows, "rows_kept": self.kept_rows},
            )

    def accounting(self) -> dict[str, Any]:
        if not self.groups:
            return {}
        for key, counts in self.common.items():
            self.groups[key]["common"] = [
                {"channel": c, "text": t[:100], "count": n}
                for (c, t), n in counts.most_common(10)
                if n > 1
            ]
        return {
            "omissions": list(self.groups.values()),
            "rows_lost": self.lost_rows,
            "omitted_channels": sorted(self.channels),
            "missing_channels": sorted(self.reported - self.numeric),
        }
