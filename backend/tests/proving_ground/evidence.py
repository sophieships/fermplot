"""Match omissions to fermPlot's source accounting or a captured notice."""

import re
from pathlib import Path

from openpyxl.utils import get_column_letter, range_boundaries

from app.core import profiled_samples, profiled_table
from app.core.layout_profile import MAX_RECORDS, execute, preview_samples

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
        if ":" in address:
            left, top, right, bottom = range_boundaries(address)
            if left == right and left and top and bottom:
                title = "Left out of readings ("
                suffix = f" · {Path(item.file).name} · "
                if sheet:
                    suffix += sheet.strip("'") + " · "
                suffix += f"rows {top}–{bottom}"
                lines = screen.text.splitlines()
                for i, line in enumerate(lines):
                    if line.startswith(title) and line.endswith(suffix):
                        for column in lines[i + 1 :]:
                            if not column.startswith("Column "):
                                break
                            if column.startswith(f"Column {left} ·"):
                                return True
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


def layout_accounting(source, data):
    if source.parser_version not in (
        profiled_table.PARSER_VERSION,
        profiled_samples.PARSER_VERSION,
    ):
        return [], None, None
    profile = profiled_table.StoredTable.model_validate_json(source.interpretation_options)
    sheet = getattr(profile.container, "sheet", None)
    if not profile.unread_rows:
        return [], profile.series, sheet
    zone = source.interpretation_timezone
    read = (
        preview_samples(data, profile, zone, limit=MAX_RECORDS)
        if profile.target == "samples"
        else execute(data, profile, timezone=zone)
    )
    accounting = read["metadata"]["accounting"]
    sheet = accounting.get("sheet")
    prefix = f"{sheet}!" if sheet else ""
    return [prefix + str(row) for row in accounting["unread_row_numbers"]], profile.series, sheet


def missing_markers(parse, check):
    gaps = set()
    for group in parse.get("omissions", []):
        for item in group["items"]:
            if group["reason"] == "excluded by row label":
                continue
            at = item["cell"]
            match = re.fullmatch(r"R(\d+)C(\d+)", at)
            if not match:
                check.unread.append(at.removeprefix("Row "))
                continue
            first, col = map(int, match.groups())
            for row in range(first, item.get("end_row", first) + 1):
                check.unread.append(f"{get_column_letter(col)}{row}")
                if group["reason"] == "declared missing code":
                    gaps.add((row, item["channel"]))
    return gaps
