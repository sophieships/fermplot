"""Formula-safe CSV cell rendering shared by every CSV export surface."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from typing import IO, Any

# TAB and CR are triggers because a reader that trims them evaluates what follows;
# LF is not: no spreadsheet evaluates a cell starting with a newline.
FORMULA_TRIGGERS = frozenset({"=", "+", "-", "@", "\t", "\r"})
ESCAPE_PREFIX = "'"

# Strict on purpose: "-1,000" and "-inf" are not plain numbers and stay escaped.
_NUMERIC = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def safe_cell(value: Any) -> str:
    """Render one CSV cell so a spreadsheet cannot read it as a formula.

    The text is apostrophe-prefixed unless it is empty or a plain number.
    """
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        text = json.dumps(value, sort_keys=True)
    else:
        text = value if isinstance(value, str) else str(value)
    # Spreadsheets evaluate past leading spaces. The numeric check runs on the same
    # text, not a strip(): "\t-5" leads with a trigger.
    probe = text.lstrip(" ")
    if probe[:1] in FORMULA_TRIGGERS and not _NUMERIC.fullmatch(probe.rstrip()):
        return f"{ESCAPE_PREFIX}{text}"
    return text


class SafeCsvWriter:
    """CSV writer that renders every field through ``safe_cell``."""

    def __init__(self, stream: IO[str]) -> None:
        self._writer = csv.writer(stream)

    def writerow(self, row: Iterable[Any]) -> None:
        """Write one row of formula-safe cells."""
        self._writer.writerow([safe_cell(value) for value in row])
