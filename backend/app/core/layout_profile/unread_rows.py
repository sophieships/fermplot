"""The data rows a layout profile's ``unread_rows`` leaves unread in one pass over a file."""

from __future__ import annotations

from collections.abc import Sequence

from app.core.layout_profile.grammar import UnreadRows
from app.core.layout_profile.refusal import LAYOUT_UNREAD_TEXT_ABSENT, LayoutRefusal, echo
from app.core.layout_profile.workbook_cells import Cell, cell_text


class Unread:
    """The one-based rows left unread so far, and the listed texts that labelled them."""

    def __init__(self, rule: UnreadRows | None, find: Sequence[str]) -> None:
        self.rule = rule
        self.find = find
        self.rows: list[int] = []
        self.found: set[str] = set()

    def holds(self, index: int, cells: Sequence[Cell]) -> bool:
        """Return whether the row is unread, noting its row and its text when it is."""
        if self.rule is None:
            return False
        text = cell_text(cells[self.rule.column]).strip()
        if text not in self.rule.texts:
            return False
        self.rows.append(index + 1)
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
