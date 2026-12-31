"""Cases where the plain CSV reader would interpret metadata as measurements."""

import csv
import io

from app.core.layout_profile.across import time_row
from app.core.layout_profile.column_names import SAMPLE_NAME, UNIT_NAME, VESSEL_NAME
from app.core.layout_profile.quality_proposal import QUALITY_NAME, SENTINEL
from app.core.layout_profile.sections import title_key
from app.core.layout_profile.sniff import looks_valued
from app.core.layout_profile.units import marks_units_row
from app.core.layout_profile.vessels import vessel_label


def needs_layout_review(header: list[str], text: str) -> bool:
    """Check the bounded upload sample before preselecting the plain time-series reader."""
    names = [cell.strip() for cell in header]
    if any(
        QUALITY_NAME.search(name)
        or VESSEL_NAME.fullmatch(name)
        or SAMPLE_NAME.fullmatch(name)
        or UNIT_NAME.fullmatch(name)
        for name in names
    ):
        return True
    if len({title_key(label) for name in names if (label := vessel_label(name)) is not None}) > 1:
        return True
    left = time_row(names)
    if left is not None and all(looks_valued(name) for name in names[left + 1 :]):
        return True
    rows = csv.reader(io.StringIO(text, newline=""))
    for row in rows:
        if row == header:
            break
    seen = set()
    for number, row in enumerate(rows):
        if row == header or (number == 0 and any(marks_units_row(cell) for cell in row)):
            return True
        if (
            names[0].casefold() in {"type", "record type"}
            and row
            and row[0].strip() in {"K", "R", "M"}
        ):
            return True
        for position, cell in enumerate(row):
            value = cell.strip()
            if SENTINEL.fullmatch(value):
                if (position, value) in seen:
                    return True
                seen.add((position, value))
    return False
