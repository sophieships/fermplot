"""Cases where the plain CSV reader would interpret metadata as measurements."""

import csv
import io
import re

from app.core.layout_profile.across import time_row
from app.core.layout_profile.column_names import (
    SAMPLE_NAME,
    UNIT_NAME,
    VESSEL_NAME,
    count_columns,
    metadata,
)
from app.core.layout_profile.quality_proposal import quality_signal
from app.core.layout_profile.sections import looks_valued, names_clock, title_key
from app.core.layout_profile.units import header_unit, marks_units_row
from app.core.layout_profile.vessels import vessel_label


def possible_sample_clock(header: str) -> bool:
    """Keep possible collection times out of untimed sample measurements."""
    key = title_key(header)
    return (
        names_clock(header)
        or header_unit(header) is not None
        or key in {"eft", "collectedat", "sampledat"}
        or re.match(r"^(?:sample|sampling|collection|elapsed)?(?:time|date)", key) is not None
    )


def needs_layout_review(header: list[str], text: str) -> bool:
    """Check the bounded upload sample before preselecting the plain time-series reader."""
    names = [cell.strip() for cell in header]
    if count_columns(names) or any(
        metadata(name)
        or name.casefold() in {"validation", "status", "approval", "freigabe"}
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
    body = list(rows)
    for number, row in enumerate(body):
        if row == header or (number == 0 and any(marks_units_row(cell) for cell in row)):
            return True
        if (
            names[0].casefold() in {"type", "record type"}
            and row
            and row[0].strip() in {"K", "R", "M"}
        ):
            return True
    return quality_signal(names, body)
