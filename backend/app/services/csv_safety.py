"""Formula-safe CSV cell rendering shared by every CSV export surface."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from typing import IO, Any

# Spreadsheets treat a cell starting with one of these as an expression, so a
# value carrying user or instrument text can otherwise execute on open.
FORMULA_TRIGGERS = frozenset({"=", "+", "-", "@", "\t", "\r"})
ESCAPE_PREFIX = "'"

# A signed or exponent-bearing number is data, not an expression: escaping it
# would corrupt the value it is meant to protect.
_NUMERIC = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def safe_cell(value: Any) -> str:
    """Render one CSV cell so a spreadsheet cannot read it as a formula.

    Args:
        value: Cell value; ``None`` becomes empty, mappings and sequences are
            JSON-encoded, everything else is stringified.

    Returns:
        The cell text, prefixed with an apostrophe when a spreadsheet would
        otherwise evaluate it.
    """
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        text = json.dumps(value, sort_keys=True)
    else:
        text = value if isinstance(value, str) else str(value)
    if not text or _NUMERIC.fullmatch(text.strip()):
        return text
    # Leading spaces do not stop a spreadsheet from evaluating what follows.
    if text.lstrip(" ")[:1] in FORMULA_TRIGGERS:
        return f"{ESCAPE_PREFIX}{text}"
    return text


class SafeCsvWriter:
    """CSV writer that renders every field through :func:`safe_cell`."""

    def __init__(self, stream: IO[str]) -> None:
        self._writer = csv.writer(stream)

    def writerow(self, row: Iterable[Any]) -> None:
        """Write one row of formula-safe cells."""
        self._writer.writerow([safe_cell(value) for value in row])
