"""Formula-safe CSV cell rendering shared by every CSV export surface."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from typing import IO, Any

# A spreadsheet reads a cell starting with =, +, - or @ as a formula. TAB and CR
# are escaped too because a reader that trims them hands the trigger behind them
# straight to the parser. LF is deliberately absent: it is not on the OWASP list
# and no spreadsheet evaluates a cell whose text starts with a newline.
FORMULA_TRIGGERS = frozenset({"=", "+", "-", "@", "\t", "\r"})
ESCAPE_PREFIX = "'"

# A signed or exponent-bearing number is data, not a formula: escaping it would
# corrupt the value the escaping exists to protect. The pattern is deliberately
# strict, so anything a spreadsheet would not read as a plain number — "-1,000",
# "-inf" — is still ticked. A stray apostrophe costs a reader one strip; a missed
# formula costs more.
_NUMERIC = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def safe_cell(value: Any) -> str:
    """Render one CSV cell so a spreadsheet cannot read it as a formula.

    Args:
        value: Cell value; ``None`` becomes empty, dicts and lists are
            JSON-encoded, everything else is stringified.

    Returns:
        The cell text, prefixed with an apostrophe unless it is empty or reads
        as a plain number.
    """
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        text = json.dumps(value, sort_keys=True)
    else:
        text = value if isinstance(value, str) else str(value)
    # Leading spaces do not stop a spreadsheet from evaluating what follows, so
    # the trigger is looked for behind them. The numeric exemption is applied to
    # the same text, never to a strip() of it: "\t-5" leads with a trigger even
    # though the digits behind it look like a number.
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
