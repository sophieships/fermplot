"""The bounds an xlsx read keeps, and the refusals for a workbook past them or malformed.

Every list the read builds from a part's XML is counted here as it grows, and every area
the reader walks is checked against the cell bound before the walk.
"""

from __future__ import annotations

import re

from app.core.layout_profile.refusal import (
    LAYOUT_WORKBOOK_INVALID,
    LayoutRefusal,
    bound_refusal,
    echo,
)

MIB = 1024 * 1024
LIMITS: dict[str, int] = {
    "directory_bytes": MIB,
    "members": 1_024,
    "member_bytes": 96 * MIB,
    "read_bytes": 128 * MIB,
    "depth": 256,
    "sheets": 1_024,
    "relationships": 4_096,
    "defined_names": 65_536,
    "number_formats": 65_536,
    "styles": 65_536,
    "shared_strings": 4_000_000,
    "shared_text": 64 * MIB,
    "rows": 1_048_576,
    "cell_elements": 4_000_000,
    "cells": 4_000_000,
    "merges": 10_000,
    "merged_cells": 4_000_000,
    "column_spans": 16_384,
}
_INTEGER = re.compile(r"[0-9]{1,9}", re.ASCII)


def invalid(failure: str, message: str, **context: object) -> LayoutRefusal:
    """Refuse bytes that are not a workbook calamine and this reader can both read."""
    return LayoutRefusal(LAYOUT_WORKBOOK_INVALID, message, {"failure": failure, **context})


def check(bound: str, found: int, **context: object) -> None:
    """Refuse when ``found`` passes the limit of ``bound``.

    Raises:
        LayoutRefusal: ``layout_bound_exceeded``.
    """
    limit = LIMITS[bound]
    if found > limit:
        raise bound_refusal(bound, limit, found, **context)


def check_area(sheet: str, rows: int, columns: int) -> None:
    """Refuse a walk over ``rows`` rows from row 1 and ``columns`` columns from column A.

    Raises:
        LayoutRefusal: ``layout_bound_exceeded`` (``cells``).
    """
    check("cells", rows * columns, sheet=sheet)


def integer(text: str, what: str, **context: object) -> int:
    """Return an attribute's number, refusing any text calamine might read differently.

    Raises:
        LayoutRefusal: ``layout_workbook_invalid`` (``attribute``) unless the text is one
            to nine ASCII digits.
    """
    if _INTEGER.fullmatch(text) is None:
        raise invalid("attribute", f"The workbook has {what} {echo(text)!r}", **context)
    return int(text)


class Tally:
    """Counts of what one part declares, each refused as it passes its limit."""

    def __init__(self, **context: object) -> None:
        self.limits = dict(LIMITS)
        self.found = dict.fromkeys(LIMITS, 0)
        self.context = context

    def add(self, bound: str) -> None:
        """Count one more of ``bound``.

        Raises:
            LayoutRefusal: ``layout_bound_exceeded`` past the bound's limit.
        """
        found = self.found[bound] + 1
        self.found[bound] = found
        if found > self.limits[bound]:
            raise bound_refusal(bound, self.limits[bound], found, **self.context)

    def reach(self, bound: str, found: int) -> None:
        """Refuse when ``found`` passes the limit of ``bound``.

        Raises:
            LayoutRefusal: ``layout_bound_exceeded`` past the bound's limit.
        """
        if found > self.limits[bound]:
            raise bound_refusal(bound, self.limits[bound], found, **self.context)
