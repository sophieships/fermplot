"""The data rows a layout profile's ``unread_rows`` leaves unread in one pass over a file."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from app.core.layout_profile.grammar import MAX_COLUMNS, UNREAD_TEXTS, UnreadRows
from app.core.layout_profile.refusal import (
    ECHO_CHARS,
    LAYOUT_UNREAD_TEXT_ABSENT,
    LayoutRefusal,
    echo,
)
from app.core.layout_profile.workbook_cells import Cell, cell_text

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
