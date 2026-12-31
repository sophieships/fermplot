"""Match omissions to fermPlot's source accounting or a captured notice."""

import re
from pathlib import Path

from openpyxl.utils import get_column_letter, range_boundaries

NOTICE = re.compile(
    r"\b(?:unread|left out|skipped|excluded|omitted|ignored|not read|not imported)\b", re.I
)


def _locations(at):
    sheet, _, address = at.rpartition("!")
    prefix = sheet.strip("'") + "!" if sheet else ""
    if ":" not in address:
        return {prefix + address}
    left, top, right, bottom = range_boundaries(address)
    rows = range(top, bottom + 1) if top else [None]
    columns = range(left, right + 1) if left else [None]
    return {
        prefix + (get_column_letter(c) if c else "") + (str(r) if r else "")
        for r in rows
        for c in columns
    }


def _notice(item, screens):
    sheet, _, address = item.at.rpartition("!")
    ref = re.compile(r"(?<![\w:])" + re.escape(address) + r"(?![\w:])")
    for screen in screens:
        if Path(item.file).name not in screen.text:
            continue
        for line in screen.text.splitlines():
            if NOTICE.search(line) and (not sheet or sheet.strip("'") in line) and ref.search(line):
                return True
    return False


def omissions_match(truth, imports, screens):
    accounted = {
        (file, cell)
        for file, check in imports.items()
        for at in check.unread
        for cell in _locations(at)
    }
    expected = set()
    for item in truth.left_out:
        cells = {(item.file, cell) for cell in _locations(item.at)}
        if not cells <= accounted and not _notice(item, screens):
            return False
        expected.update(cells)
    return accounted <= expected
