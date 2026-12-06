"""Read the strings and number formats shared by a workbook's worksheets."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Union

from skeleton_reading import SkeletonRefused
from skeleton_xlsx_archive import Archive, check_bound

Value = Union[str, float, bool, date, time, timedelta]
DAY = timedelta(days=1)
EPOCH = {False: date(1899, 12, 30), True: date(1904, 1, 1)}
INHERITED = "set on its row or column, which the reader does not apply to the stored number"
SCALES = "which scales the stored number"
SERIAL_LIMIT = 2_957_004
BUILTIN_DATES = frozenset((*range(14, 23), *range(27, 37), 45, 47, *range(50, 59)))
BUILTIN_CODES = {
    0: "General",
    9: "0%",
    10: "0.00%",
    14: "mm-dd-yy",
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: "m/d/yy h:mm",
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mmss.0",
}
FORMAT_LITERAL = re.compile(r'"[^"]*"|\\.|\[[^\[\]]*\]|_.|\*.')
THOUSANDS_SCALE = re.compile(r"[0#?],+(?![0#?,])")
EXCEL_ESCAPE = re.compile(r"_x([0-9a-fA-F]{4})_")
INTEGER = re.compile(r"[0-9]{1,9}")
NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
ISO_MOMENT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?")
ISO_TIME = re.compile(r"[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?")


@dataclass(frozen=True)
class Style:
    """A number format's code, numeric scaling, and serial date or duration kind."""

    code: str
    scales: bool = False
    kind: str = ""


GENERAL = Style("General")


def integer(text: str, what: str) -> int:
    """Read an unsigned workbook attribute or index."""
    if not INTEGER.fullmatch(text):
        raise SkeletonRefused(f"invalid {what} {text!r}")
    return int(text)


def raw_text(value: float) -> str:
    """Return the shortest decimal that reads back as the number."""
    return repr(value).removesuffix(".0")


def rich_text(path: list[str]) -> bool:
    """Tell whether the current element holds visible shared or inline text."""
    return path[-1:] == ["t"] and (
        path[-2:-1] in (["si"], ["is"]) or path[-3:-1] in (["si", "r"], ["is", "r"])
    )


def text_value(text: str) -> str:
    """Decode Excel character escapes in cell text."""
    if EXCEL_ESCAPE.search(text):
        text = EXCEL_ESCAPE.sub(lambda match: chr(int(match[1], 16)), text)
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return text


def read_strings(archive: Archive, member: str | None) -> list[str]:
    """Read a workbook's shared strings in index order."""
    strings: list[str] = []
    fragments: list[str] = []

    def characters(path: list[str], text: str) -> None:
        if rich_text(path):
            fragments.append(text)

    def closed(path: list[str]) -> None:
        if path[-1] == "si":
            check_bound("shared_strings", len(strings) + 1)
            strings.append(text_value("".join(fragments)))
            fragments.clear()

    if member is not None and archive.has(member):
        archive.parse(member, end=closed, text=characters)
    return strings


def _format_kind(code: str) -> str:
    quoted = escaped = ampm = False
    brackets = 0
    elapsed = ""
    for char in code:
        if escaped:
            escaped = False
        elif char in "_\\*":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted:
            lower = char.lower()
            if char == ";":
                break
            if char == "[":
                brackets = (brackets + 1) % 256
                elapsed = "["
            elif char == "]":
                if brackets == 1 and elapsed in ("h", "m", "s"):
                    return "duration"
                brackets = max(brackets - 1, 0)
                elapsed = ""
            elif brackets:
                if elapsed == "[" and lower in "hms":
                    elapsed = lower
                elif elapsed != lower:
                    elapsed = ""
            elif ampm:
                if lower in "pm/":
                    return "date"
            elif lower == "a":
                ampm = True
            elif lower in "dmhys":
                return "date"
    return ""


def _style(number: int, custom: str | None) -> Style:
    if custom is not None:
        code, kind = custom, _format_kind(custom)
    else:
        code = BUILTIN_CODES.get(number, f"built-in {number}")
        kind = "date" if number in BUILTIN_DATES else "duration" if number == 46 else ""
    bare = FORMAT_LITERAL.sub("", code)
    return Style(code, "%" in bare or THOUSANDS_SCALE.search(bare) is not None, kind)


def read_styles(archive: Archive, member: str | None) -> list[Style]:
    """Read the cell styles' number formats in index order."""
    numbers: dict[str, str] = {}
    formats: list[str] = []

    def opened(path: list[str], attrs: dict[str, str]) -> None:
        if path[-2:] == ["numFmts", "numFmt"] and "formatCode" in attrs:
            number = attrs.get("numFmtId", "")
            integer(number, "number format id")
            if number in numbers:
                raise SkeletonRefused(f"two workbook number formats share id {number!r}")
            numbers[number] = attrs["formatCode"]
            check_bound("number_formats", len(numbers))
        elif path[-2:] == ["cellXfs", "xf"]:
            formats.append(attrs.get("numFmtId", "0"))
            check_bound("styles", len(formats))

    if member is not None:
        archive.parse(member, opened)
    check_bound("format_chars", sum(len(numbers.get(number, "")) for number in formats))
    found = {
        number: _style(integer(number, "number format id"), numbers.get(number))
        for number in set(formats)
    }
    return [found[number] for number in formats]


def number_value(text: str, style: Style, date1904: bool, where: str) -> Value:
    """Read a number, applying its date or elapsed-time format when present."""
    number = float(text) if NUMBER.fullmatch(text) else math.nan
    if not math.isfinite(number):
        raise SkeletonRefused(f"{where}: {text!r} is not a finite number")
    if not style.kind:
        return number
    if abs(number) >= SERIAL_LIMIT or (style.kind == "date" and number < 0):
        raise SkeletonRefused(f"{where}: {text!r} is outside the {style.kind} serial range")
    millis = math.floor(abs(number) * 86_400_000 + 0.5)
    span = timedelta(milliseconds=millis if number >= 0 else -millis)
    if style.kind == "duration":
        return span
    epoch = datetime.combine(EPOCH[date1904], time())
    if number < 1:
        return (epoch + span % DAY).time()
    if not date1904 and number < 60:
        span += DAY
    try:
        moment = epoch + span
    except OverflowError as error:
        raise SkeletonRefused(f"{where}: {text!r} is outside the date range") from error
    return moment.date() if number.is_integer() else moment


def iso_value(text: str) -> Value:
    """Read a cell holding an ISO date or time in place of a serial."""
    base, dot, fraction = text.partition(".")
    padded = base + dot + fraction[:6].ljust(6, "0") if dot else text
    try:
        if ISO_MOMENT.fullmatch(text):
            return datetime.fromisoformat(padded)
        if ISO_TIME.fullmatch(text):
            return time.fromisoformat(padded)
        if len(text) == 10:
            return date.fromisoformat(text)
    except ValueError:
        return text
    return text
