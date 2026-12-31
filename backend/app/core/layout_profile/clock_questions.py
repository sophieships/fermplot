"""Group compatible time choices so the user can answer once per clock."""

import re

from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import TimeTyping, is_number
from app.core.layout_profile.units import header_unit, time_unit


def resolve_temps(
    typings: dict[int, TimeTyping], numbers: list[int], sheet: Sheet, decimal: str
) -> None:
    if len(typings) > 1:
        for p in list(typings):
            if (
                re.match(r"^temps\b", sheet.header[p], re.I)
                and header_unit(sheet.header[p]) is None
                and (sheet.units is None or time_unit(sheet.units[p]) is None)
                and all(is_number(t, decimal) for _, t in sheet.cells(p) if t)
            ):
                del typings[p]
                numbers.append(p)
