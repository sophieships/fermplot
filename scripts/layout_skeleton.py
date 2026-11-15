#!/usr/bin/env python3
"""Write a skeleton of a delimited export: the same layout with every value replaced.

Usage: python3 layout_skeleton.py EXPORT.csv [-o OUTPUT] [--mask-headers] [--seed N]

Header cells, units cells and preamble keys are kept and printed; read that list before
sharing the skeleton. Needs Python 3.9 or later and nothing else.
"""

from __future__ import annotations

import argparse
import random
import re
import string
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from pathlib import Path

BOMS = (
    (b"\xef\xbb\xbf", "utf-8"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)
DELIMITERS = ("\t", ";", ",", "|")
NUMBER_RE = re.compile(r"(?a)([+-]?)(\d+)(?:([.,])(\d+))?(?:([eE][+-]?)(\d+))?")
ISO_RE = re.compile(
    r"(?a)(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})"
    r"(?:(?P<sp>[T ])(?P<H>\d{2}):(?P<M>\d{2})(?::(?P<S>\d{2})(?:(?P<fs>[.,])(?P<f>\d+))?)?)?"
    r"(?P<tz>Z|[+-]\d{2}(?::?\d{2})?)?"
)
DOTTED_RE = re.compile(
    r"(?a)(?P<a>\d{1,2})\.(?P<b>\d{1,2})\.(?P<y>\d{4})"
    r"(?:(?P<sp> +)(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2})(?:(?P<fs>[.,])(?P<f>\d+))?)?)?"
)
SLASHED_RE = re.compile(
    r"(?a)(?P<a>\d{1,2})/(?P<b>\d{1,2})/(?P<y>\d{4})"
    r"(?:(?P<sp> +)(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2})(?:(?P<fs>\.)(?P<f>\d+))?)?"
    r"(?:(?P<apsp> ?)(?P<ap>[AaPp][Mm]))?)?"
)
DURATION_RE = re.compile(r"(?a)(?P<H>\d+):(?P<M>[0-5]\d):(?P<S>[0-5]\d)(?:(?P<fs>[.,])(?P<f>\d+))?")
KEY_RE = re.compile(
    r"(?P<key>[^:=]*[^\W\d_][^:=]*?)(?P<sep>[ \t]*[:=][ \t]*)(?P<value>.+)", re.DOTALL
)
UNIT_CELL_RE = re.compile(r"[\[(]?\s*[\w°%µ/·*^.\-²³]+(?: [\w°%µ/·*^.\-²³]+)?\s*[\])]?")
UNIT_MARKERS = re.compile(
    r"[°%µ/\[\]()²³]|^(?:h|hr|min|s|sec|d|rpm|mL|L|g|mg|ug|mV|V|bar|mbar|Pa|kPa|K|C|F|ppm|-)$"
)
SPACED_RE = re.compile(r"(?a)(\s*)(.*?)(\s*)", re.DOTALL)
SPACE = " \t\n\r\f\v"
MAX_KEY_LENGTH = 60
ATTEMPTS = 60
READING_CODECS = ("utf-8", "utf-16-le", "utf-16-be", "cp1252")
DELIMITER_SAMPLE = 2000


@dataclass
class Cell:
    """One field of a record, as written (`raw`) and unquoted (`value`)."""

    raw: str
    quoted: bool
    value: str


@dataclass
class Record:
    """One record of the file and the line ending that closed it."""

    cells: list[Cell]
    terminator: str


@dataclass
class Layout:
    """Where the header, units row, preamble and table rows are."""

    header: int | None
    units: int | None
    data_start: int


@dataclass
class Report:
    """The text the skeleton kept, by role, in file order."""

    kept: list[tuple[str, str]] = field(default_factory=list)

    def keep(self, role: str, text: str) -> None:
        """Record one piece of kept text."""
        if text.strip(SPACE):
            self.kept.append((role, text))


class SkeletonRefused(Exception):
    """The export cannot be skeletonized safely."""


def decode(data: bytes) -> tuple[str, str, bytes]:
    """Return the text, the codec and the byte order mark of an export."""
    for bom, codec in BOMS:
        if data.startswith(bom):
            return data[len(bom) :].decode(codec), codec, bom
    candidates = ["utf-8", "cp1252", "latin-1"]
    if 0 in data and len(data) % 2 == 0:
        orders = []
        for codec in ("utf-16-le", "utf-16-be"):
            try:
                text = data.decode(codec)
            except UnicodeDecodeError:
                continue
            breaks = "\n" in text or "\r" in text
            orders.append((breaks, sum(text.count(char) for char in DELIMITERS), codec))
        if orders and max(orders)[:2] > (False, 0):
            candidates.insert(0, max(orders)[2])
    for codec in candidates:
        try:
            text = data.decode(codec)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            break
        return text, codec, b""
    raise SkeletonRefused("the file holds NUL characters; save it as UTF-8 text and try again")


def parse_cell(raw: str) -> Cell:
    """Unquote one field if it is wholly enclosed in double quotes."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return Cell(raw, True, raw[1:-1].replace('""', '"'))
    return Cell(raw, False, raw)


def split_records(text: str, delimiter: str) -> list[Record]:
    """Split text into records, honouring double quotes and keeping line endings."""
    records: list[Record] = []
    cells: list[Cell] = []
    start = index = 0
    in_quotes = False
    length = len(text)
    while index < length:
        char = text[index]
        if in_quotes:
            if char == '"':
                if text.startswith('""', index):
                    index += 2
                    continue
                in_quotes = False
            index += 1
        elif char == '"' and index == start:
            in_quotes = True
            index += 1
        elif char == delimiter:
            cells.append(parse_cell(text[start:index]))
            index += 1
            start = index
        elif char in "\r\n":
            end = index + 2 if text.startswith("\r\n", index) else index + 1
            cells.append(parse_cell(text[start:index]))
            records.append(Record(cells, text[index:end]))
            cells = []
            index = start = end
        else:
            index += 1
    if start < length or cells:
        cells.append(parse_cell(text[start:]))
        records.append(Record(cells, ""))
    return records


def is_cleanly_split(cell: Cell, delimiter: str) -> bool:
    """Tell whether a field holds no other delimiter outside quotes or a number."""
    if cell.quoted and '"' not in cell.raw[1:-1].replace('""', ""):
        return True
    others = [char for char in DELIMITERS if char != delimiter]
    return is_data_cell(cell) or not any(char in cell.raw for char in others)


def detect_delimiter(text: str) -> str:
    """Pick the delimiter whose table rows have the fewest fields holding another delimiter."""
    best, best_score = ",", (False, -sys.maxsize, 0, 0)
    for delimiter in DELIMITERS:
        records = split_records(text, delimiter)[:DELIMITER_SAMPLE]
        counts = Counter(len(record.cells) for record in records if len(record.cells) > 1)
        table = [record.cells for record in records if any(map(is_data_cell, record.cells))]
        score = (
            bool(table),
            -sum(not is_cleanly_split(cell, delimiter) for cells in table for cell in cells),
            max(counts.values(), default=0),
            sum(is_data_cell(cell) for cells in table for cell in cells),
        )
        if score > best_score:
            best, best_score = delimiter, score
    return best


@dataclass(frozen=True)
class NumberShape:
    """How a number is written: sign, digit counts, decimal separator and exponent."""

    sign: str
    int_len: int
    padded: bool
    separator: str
    frac_len: int
    exponent: str
    exp_len: int
    exp_padded: bool

    def bounds(self, widen: int) -> tuple[Decimal, Decimal, Decimal]:
        """Return the lowest and highest value of this shape and its step."""
        digits = self.int_len + widen
        step = Decimal(1).scaleb(-self.frac_len)
        low = Decimal(0) if digits == 1 or self.padded else Decimal(10) ** (digits - 1)
        high = Decimal(10) ** digits - step
        if self.sign == "-":
            return -high, -low, step
        return low, high, step

    def render(self, value: Decimal, widen: int, rng: random.Random) -> str:
        """Write `value` in this shape, with a fresh exponent."""
        magnitude = abs(value).quantize(Decimal(1).scaleb(-self.frac_len), rounding=ROUND_FLOOR)
        whole = int(magnitude)
        text = str(whole).zfill(self.int_len + widen) if self.padded else str(whole)
        if self.frac_len:
            fraction = int((magnitude - whole).scaleb(self.frac_len))
            text += self.separator + str(fraction).zfill(self.frac_len)
        if self.exponent:
            text += self.exponent + random_digits(self.exp_len, self.exp_padded, rng)
        return self.sign + text


def random_digits(length: int, padded: bool, rng: random.Random) -> str:
    """Return `length` random digits, with no leading zero unless padded."""
    first = rng.choice(string.digits if padded or length == 1 else string.digits[1:])
    return first + "".join(rng.choice(string.digits) for _ in range(length - 1))


def parse_number(token: str) -> tuple[NumberShape, Decimal] | None:
    """Return the shape and value of a plain number, or None."""
    match = NUMBER_RE.fullmatch(token)
    if not match:
        return None
    sign, whole, separator, fraction, exponent, exp_digits = match.groups()
    shape = NumberShape(
        sign=sign,
        int_len=len(whole),
        padded=len(whole) > 1 and whole.startswith("0"),
        separator=separator or "",
        frac_len=len(fraction or ""),
        exponent=exponent or "",
        exp_len=len(exp_digits or ""),
        exp_padded=bool(exp_digits) and len(exp_digits) > 1 and exp_digits.startswith("0"),
    )
    return shape, Decimal(f"{sign}{whole}.{fraction or '0'}")


def draw(low: Decimal, high: Decimal, step: Decimal, rng: random.Random) -> Decimal:
    """Return a random multiple of `step` in [low, high]."""
    first = (low / step).to_integral_value(rounding=ROUND_CEILING)
    last = (high / step).to_integral_value(rounding=ROUND_FLOOR)
    return rng.randint(int(first), int(last)) * step


class Column:
    """Replacements for one column: consistent, distinct, never an input value."""

    def __init__(self, rng: random.Random, exclude: set[str]) -> None:
        """Start an empty mapping that avoids every text in `exclude`."""
        self.rng = rng
        self.exclude = exclude
        self.mapping: dict[str, str] = {}


class NumberColumn(Column):
    """Synthetic numbers for one column, ordered when the input is."""

    def prepare(self, tokens: Sequence[str]) -> None:
        """Map the column's numbers, keeping a sorted column sorted."""
        parsed = {token: parse_number(token) for token in tokens}
        numbers = [(token, value) for token, value in parsed.items() if value is not None]
        values = [parsed[token][1] for token in tokens if parsed[token] is not None]
        ordered = all(values[i] <= values[i + 1] for i in range(len(values) - 1))
        plain = all(shape.exponent == "" for shape, _ in (p for _, p in numbers))
        if ordered and plain and len(numbers) > 1:
            distinct = sorted(numbers, key=lambda item: item[1][1])
            for widen in range(4):
                for _ in range(ATTEMPTS):
                    result = self._ascending(distinct, widen)
                    if result is not None:
                        self.mapping.update(result)
                        return
            print("warning: a sorted column could not stay sorted", file=sys.stderr)
        for token, _ in numbers:
            self.get(token)

    def _fresh(self, text: str, token: str, used: set[str]) -> bool:
        same = set(enumerate(text.split(","))) & set(enumerate(token.split(",")))
        return text not in self.exclude and text not in used and not same

    def _ascending(
        self, distinct: list[tuple[str, tuple[NumberShape, Decimal]]], widen: int
    ) -> dict[str, str] | None:
        result: dict[str, str] = {}
        used: set[str] = set()
        previous: Decimal | None = None
        for position, (token, (shape, _)) in enumerate(distinct):
            low, high, step = shape.bounds(widen)
            if previous is not None:
                low = max(low, ((previous / step).to_integral_value(ROUND_FLOOR) + 1) * step)
            if low > high:
                return None
            ceiling = max(low, low + (high - low) * 2 / (len(distinct) - position + 1))
            for _ in range(20):
                value = draw(low, ceiling, step, self.rng)
                text = shape.render(value, widen, self.rng)
                if self._fresh(text, token, used):
                    break
            else:
                return None
            result[token] = text
            used.add(text)
            previous = value
        return result

    def get(self, token: str) -> str:
        """Return the synthetic number for `token`, drawing one the first time."""
        if token not in self.mapping:
            parsed = parse_number(token)
            assert parsed is not None
            shape = parsed[0]
            used = set(self.mapping.values())
            widen = 0
            while True:
                for _ in range(ATTEMPTS):
                    low, high, step = shape.bounds(widen)
                    text = shape.render(draw(low, high, step, self.rng), widen, self.rng)
                    if self._fresh(text, token, used):
                        self.mapping[token] = text
                        return text
                widen += 1
        return self.mapping[token]


def shape_placeholder(text: str, rng: random.Random) -> str:
    """Replace every word character: a numeral by a digit, the rest by an ASCII letter."""
    out = []
    for char in text:
        if char.isascii() and not char.isalnum():
            out.append(char)
            continue
        pool = string.ascii_uppercase if char.isupper() else string.ascii_lowercase
        if char.isnumeric():
            pool = string.digits
        out.append(rng.choice(pool.replace(char, "")))
    return "".join(out)


class TextColumn(Column):
    """Placeholders of the same shape for one column."""

    def get(self, token: str) -> str:
        """Return the placeholder for `token`, drawing one the first time."""
        if token not in self.mapping:
            used = set(self.mapping.values())
            candidate = shape_placeholder(token, self.rng)
            attempt = 0
            while candidate == token or candidate in self.exclude or candidate in used:
                attempt += 1
                candidate = shape_placeholder(token, self.rng) + "".join(
                    self.rng.choice(string.ascii_lowercase) for _ in range(attempt // ATTEMPTS)
                )
            self.mapping[token] = candidate
        return self.mapping[token]


def has_word_character(text: str) -> bool:
    """Tell whether text holds a word character: a letter, a digit or any non-ASCII one."""
    return any(char.isalnum() or not char.isascii() for char in text)


def time_match(token: str) -> tuple[str, re.Match[str]] | None:
    """Return the timestamp or duration family of a token and its match."""
    for family, pattern in (
        ("iso", ISO_RE),
        ("dotted", DOTTED_RE),
        ("slashed", SLASHED_RE),
        ("duration", DURATION_RE),
    ):
        match = pattern.fullmatch(token)
        if match:
            return (family, match) if is_valid_moment(family, match) else None
    return None


def is_valid_moment(family: str, match: re.Match[str]) -> bool:
    """Tell whether a matched timestamp names a real date and time."""
    if family == "duration":
        return True
    year = int(match.group("y"))
    orders = {month_day(family, match, day_first) for day_first in (True, False)}
    hour = minute = second_of_minute = 0
    if match.group("H") is not None:
        hour, minute = int(match.group("H")), int(match.group("M"))
        second_of_minute = int(match.group("S") or 0)
        if family == "slashed" and match.group("ap"):
            if not 1 <= hour <= 12:
                return False
            hour %= 12
    return any(is_date(year, month, day, hour, minute, second_of_minute) for month, day in orders)


def month_day(family: str, match: re.Match[str], day_first: bool) -> tuple[int, int]:
    """Return the month and day of a matched date."""
    if family == "iso":
        return int(match.group("m")), int(match.group("d"))
    first, second = int(match.group("a")), int(match.group("b"))
    return (second, first) if family == "dotted" or day_first else (first, second)


def is_date(year: int, month: int, day: int, hour: int = 0, minute: int = 0, sec: int = 0) -> bool:
    """Tell whether the fields name a real moment."""
    try:
        datetime(year, month, day, hour, minute, sec, tzinfo=timezone.utc)
    except ValueError:
        return False
    return True


def kind(token: str) -> str:
    """Classify a stripped cell as empty, symbol, number, time or text."""
    if not token:
        return "empty"
    if not has_word_character(token):
        return "symbol"
    if parse_number(token):
        return "number"
    if time_match(token):
        return "time"
    return "text"


def pad(number: int, padded: bool) -> str:
    """Write a date or time field, zero-padded when the file pads it."""
    return f"{number:02d}" if padded else str(number)


def fraction_text(microseconds: int, digits: int) -> str:
    """Write the first `digits` fractional-second digits of `microseconds`."""
    return f"{microseconds:06d}"[:digits].ljust(digits, "0")


class TimeShifter:
    """One random shift per file for timestamps and durations, written in their format."""

    def __init__(self, tokens: Iterable[str], rng: random.Random, exclude: set[str]) -> None:
        """Choose shifts under which no token becomes an input value."""
        self.rng = rng
        self.matches = {token: found for token in set(tokens) if (found := time_match(token))}
        self.padding = self._padding()
        self.order = self._slash_order()
        self.year_shift, self.second_shift = 0, 0
        for _ in range(ATTEMPTS * 4):
            self._choose()
            try:
                shifted = {self.shift(token) for token in self.matches}
            except OverflowError:
                continue
            if not shifted & exclude:
                return
        raise RuntimeError("could not shift the timestamps away from every input value")

    def _padding(self) -> dict[tuple[str, str], bool]:
        padding: dict[tuple[str, str], bool] = {}
        for family, match in self.matches.values():
            for name in ("a", "b", "H"):
                if name not in match.re.groupindex or match.group(name) is None:
                    continue
                text = match.group(name)
                key = (family, name)
                if len(text) == 1:
                    padding[key] = False
                elif key not in padding:
                    padding[key] = True
        return padding

    def _slash_order(self) -> str:
        slashed = [m for family, m in self.matches.values() if family == "slashed"]
        day_first = any(int(m.group("a")) > 12 for m in slashed)
        month_first = any(int(m.group("b")) > 12 for m in slashed)
        if day_first != month_first:
            return "day-first" if day_first else "month-first"
        return "unknown"

    def _choose(self) -> None:
        rng = self.rng
        self.offset = timedelta(
            days=rng.choice((-1, 1)) * rng.randint(200, 4000),
            seconds=rng.randint(1, 86399),
            microseconds=rng.randint(0, 999999),
        )
        self.duration_offset = Decimal(rng.randint(60, 48 * 3600)) + Decimal(
            rng.randint(0, 999999)
        ).scaleb(-6)
        durations = [m for family, m in self.matches.values() if family == "duration"]
        if durations:
            room = min(
                10 ** max(len(m.group("H")), 2) * 3600 - 1 - self._duration_seconds(m)
                for m in durations
            )
            if room >= 60:
                self.duration_offset = min(self.duration_offset, Decimal(room))
        slashed = [m for family, m in self.matches.values() if family == "slashed"]
        ambiguous = slashed if self.order == "unknown" else []
        years = [int(m.group("y")) for m in ambiguous]
        if years:
            choices = [
                shift
                for shift in range(-40, 41, 4)
                if shift
                and 1 <= min(years) + shift
                and max(years) + shift <= 9999
                and all(self._same_dates(m, shift) for m in ambiguous)
            ]
            self.year_shift = rng.choice(choices) if choices else 0
            seconds = [self._second_of_day(m) for m in ambiguous if m.group("H") is not None]
            if seconds:
                low, high = -min(seconds), 86399 - max(seconds)
                options = [value for value in (rng.randint(low, high) for _ in range(5)) if value]
                self.second_shift = options[0] if options else 0

    @staticmethod
    def _same_dates(match: re.Match[str], shift: int) -> bool:
        year, a, b = int(match.group("y")), int(match.group("a")), int(match.group("b"))
        return all(
            is_date(year, month, day) == is_date(year + shift, month, day)
            for month, day in ((a, b), (b, a))
        )

    @staticmethod
    def _duration_seconds(match: re.Match[str]) -> int:
        return int(match.group("H")) * 3600 + int(match.group("M")) * 60 + int(match.group("S"))

    @staticmethod
    def _second_of_day(match: re.Match[str]) -> int:
        hour = int(match.group("H")) % 12 if match.group("ap") else int(match.group("H"))
        if match.group("ap") and match.group("ap").lower() == "pm":
            hour += 12
        return hour * 3600 + int(match.group("M")) * 60 + int(match.group("S") or 0)

    def shift(self, token: str) -> str:
        """Return the shifted form of a timestamp or duration token."""
        family, match = self.matches[token]
        if family == "duration":
            return self._shift_duration(match)
        if family == "slashed" and self.order == "unknown":
            return self._shift_ambiguous(match)
        return self._shift_date(family, match)

    def _shift_duration(self, match: re.Match[str]) -> str:
        fraction = match.group("f") or ""
        total = Decimal(self._duration_seconds(match)) + Decimal(f"0.{fraction or '0'}")
        total += self.duration_offset
        whole = int(total)
        hours, rest = divmod(whole, 3600)
        minutes, seconds = divmod(rest, 60)
        text = str(hours).zfill(len(match.group("H"))) + f":{minutes:02d}:{seconds:02d}"
        if fraction:
            micro = int((total - whole).scaleb(6))
            text += match.group("fs") + fraction_text(micro, len(fraction))
        return text

    def _parse(self, family: str, match: re.Match[str]) -> datetime:
        month, day = month_day(family, match, self.order == "day-first")
        hour = 0
        if match.group("H") is not None:
            hour = (
                self._second_of_day(match) // 3600 if family == "slashed" else int(match.group("H"))
            )
        micro = int((match.group("f") or "")[:6].ljust(6, "0"))
        return datetime(
            int(match.group("y")),
            month,
            day,
            hour,
            int(match.group("M") or 0),
            int(match.group("S") or 0),
            micro,
            tzinfo=timezone.utc,
        )

    def _shift_date(self, family: str, match: re.Match[str]) -> str:
        moment = self._parse(family, match) + self.offset
        if family == "iso":
            text = f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}"
        else:
            first, second = (
                (moment.day, moment.month)
                if family == "dotted" or self.order == "day-first"
                else (moment.month, moment.day)
            )
            mark = "." if family == "dotted" else "/"
            first_text = pad(first, self.padding.get((family, "a"), True))
            second_text = pad(second, self.padding.get((family, "b"), True))
            text = f"{first_text}{mark}{second_text}{mark}{moment.year:04d}"
        if match.group("H") is not None:
            text += match.group("sp") + self._clock(family, match, moment)
        if family == "iso" and match.group("tz"):
            text += match.group("tz")
        return text

    def _clock(self, family: str, match: re.Match[str], moment: datetime) -> str:
        hour = moment.hour
        meridiem = match.group("ap") if family == "slashed" else None
        if meridiem:
            hour = hour % 12 or 12
        text = pad(hour, self.padding.get((family, "H"), True)) + f":{moment.minute:02d}"
        if match.group("S") is not None:
            text += f":{moment.second:02d}"
            if match.group("f"):
                text += match.group("fs") + fraction_text(moment.microsecond, len(match.group("f")))
        if meridiem:
            label = "am" if moment.hour < 12 else "pm"
            text += match.group("apsp") + (label if meridiem.islower() else label.upper())
        return text

    def _shift_ambiguous(self, match: re.Match[str]) -> str:
        text = (
            f"{match.group('a')}/{match.group('b')}/{int(match.group('y')) + self.year_shift:04d}"
        )
        if match.group("H") is None:
            return text
        second = self._second_of_day(match) + self.second_shift
        micro = int((match.group("f") or "")[:6].ljust(6, "0"))
        moment = datetime(2000, 1, 1, tzinfo=timezone.utc) + timedelta(0, second, micro)
        return text + match.group("sp") + self._clock("slashed", match, moment)


def is_data_cell(cell: Cell) -> bool:
    """Tell whether a field holds a number, timestamp or duration."""
    return kind(cell.value.strip(SPACE)) in ("number", "time")


def is_units_row(record: Record) -> bool:
    """Tell whether every filled field of a text record looks like a unit."""
    values = [cell.value.strip(SPACE) for cell in record.cells if cell.value.strip(SPACE)]
    return bool(values) and all(
        len(value) <= 12 and UNIT_CELL_RE.fullmatch(value) and UNIT_MARKERS.search(value)
        for value in values
    )


def filled_count(record: Record) -> int:
    """Count the fields of a record that hold something."""
    return sum(bool(cell.value.strip(SPACE)) for cell in record.cells)


def find_layout(records: Sequence[Record]) -> Layout:
    """Find the header, units row and preamble."""
    rows = [index for index, record in enumerate(records) if filled_count(record)]
    values = [sum(map(is_data_cell, record.cells)) for record in records]
    data = [count > 0 for count in values]
    candidates: list[tuple[int, int | None]] = []
    units_rows: set[int] = set()
    for position, index in enumerate(rows):
        record = records[index]
        if data[index] or index in units_rows:
            continue
        following = rows[position + 1 : position + 3]
        units = None
        if (
            len(following) == 2
            and not data[following[0]]
            and len(records[following[0]].cells) == len(record.cells)
            and is_units_row(records[following[0]])
        ):
            units, following = following[0], following[1:]
        if not following or not data[following[0]]:
            continue
        below = records[following[0]]
        index_column = not record.cells[0].value.strip(SPACE) and below.cells[0].value.strip(SPACE)
        width = filled_count(record) + bool(index_column)
        if len(below.cells) == len(record.cells) and filled_count(below) <= width:
            candidates.append((index, units))
            if units is not None:
                units_rows.add(units)
    best: tuple[int, int | None] | None = None
    best_count = -1
    for position, (header, units) in enumerate(candidates):
        end = candidates[position + 1][0] if position + 1 < len(candidates) else len(records)
        count = sum(values[header:end])
        if count >= best_count:
            best, best_count = (header, units), count
    if best is None:
        return Layout(header=None, units=None, data_start=0)
    header, units = best
    return Layout(header=header, units=units, data_start=(header if units is None else units) + 1)


def is_key(text: str) -> bool:
    """Tell whether preamble text can be kept as a key: short text holding no digit."""
    return len(text) <= MAX_KEY_LENGTH and not any(char.isdigit() for char in text)


def split_key(text: str) -> tuple[str, str] | None:
    """Split `Key: value` text into the kept prefix and the value, or return None."""
    match = KEY_RE.fullmatch(text)
    if not match or not is_key(match.group("key")):
        return None
    return match.group("key") + match.group("sep"), match.group("value")


@dataclass
class Skeleton:
    """The rewritten file, its codec and the text it kept."""

    data: bytes
    codec: str
    report: Report


def skeletonize(data: bytes, *, mask_headers: bool = False, seed: int | None = None) -> Skeleton:
    """Return the skeleton of a delimited export."""
    with localcontext() as context:
        context.prec = max(context.prec, 2 * max(map(len, data.split()), default=0) + 10)
        skeleton = rewrite(data, mask_headers, random.Random(seed))
    kept = [text for _, text in skeleton.report.kept]
    line = first_survivor(data, skeleton.data, skeleton.codec, kept)
    if line is not None:
        raise SkeletonRefused(
            f"line {line}: a value could survive; could not be skeletonized safely"
        )
    return skeleton


def unmarked(data: bytes) -> bytes:
    """Return the bytes after any byte order mark."""
    return next((data[len(bom) :] for bom, _ in BOMS if data.startswith(bom)), data)


def first_survivor(source: bytes, skeleton: bytes, codec: str, kept: list[str]) -> int | None:
    """Return the line of the first input field a reader could still find in the skeleton.

    Every codec that decodes both files is tried with every delimiter. Outside the kept
    text, a field equal to its input field may hold no word character, and under the
    chosen codec no skeleton field may hold a non-ASCII one: every replacement is ASCII.
    """
    for reading in dict.fromkeys((codec, *READING_CODECS)):
        try:
            texts = [unmarked(data).decode(reading) for data in (source, skeleton)]
        except UnicodeDecodeError:
            continue
        shown = {text.encode(codec).decode(reading, errors="ignore") for text in kept}
        pieces = sorted(shown | set(kept), key=len, reverse=True)
        for delimiter in DELIMITERS:
            before, after = (split_records(text, delimiter) for text in texts)
            for line in range(min(len(before), len(after))):
                old = before[line].cells
                for position, cell in enumerate(after[line].cells):
                    value = cell.value
                    same = position < len(old) and value == old[position].value
                    for piece in pieces:
                        value = value.replace(piece, "") if piece else value
                    copied = has_word_character(value) if same else not value.isascii()
                    if copied and (same or reading == codec):
                        return line + 1
    return None


def rewrite(data: bytes, mask_headers: bool, rng: random.Random) -> Skeleton:
    """Rewrite an export with every value replaced, recording the text it kept."""
    text, codec, bom = decode(data)
    delimiter = detect_delimiter(text)
    records = split_records(text, delimiter)
    layout = find_layout(records)
    report = Report()

    preamble_plan: dict[tuple[int, int], tuple[str, str] | None] = {}
    values: list[str] = []
    preamble_end = layout.header or 0
    for row in range(preamble_end):
        filled = [i for i, cell in enumerate(records[row].cells) if cell.value.strip(SPACE)]
        for position, column in enumerate(filled):
            core = records[row].cells[column].value.strip(SPACE)
            split = split_key(core) if kind(core) == "text" else None
            if position == 0 and split:
                preamble_plan[(row, column)] = split
                values.append(split[1].strip(SPACE))
            elif position == 0 and len(filled) > 1 and kind(core) == "text" and is_key(core):
                preamble_plan[(row, column)] = (core, "")
            else:
                preamble_plan[(row, column)] = None
                values.append(core)
    columns: dict[int, list[str]] = {}
    for row in range(layout.data_start, len(records)):
        for column, cell in enumerate(records[row].cells):
            core = cell.value.strip(SPACE)
            if core:
                columns.setdefault(column, []).append(core)
                values.append(core)

    exclude = set(values)
    shifter = TimeShifter((core for core in exclude if kind(core) == "time"), rng, exclude)
    numbers: dict[str, NumberColumn] = {"preamble": NumberColumn(rng, exclude)}
    texts = {scope: TextColumn(rng, exclude) for scope in ("preamble", "header")}
    for column, tokens in sorted(columns.items()):
        numbers[f"column {column}"] = NumberColumn(rng, exclude)
        numbers[f"column {column}"].prepare([t for t in tokens if kind(t) == "number"])
        texts[f"column {column}"] = TextColumn(rng, exclude)

    def replace(core: str, scope: str) -> str:
        category = kind(core)
        if category == "number":
            return numbers[scope].get(core)
        if category == "time":
            family, match = time_match(core)
            if family == "iso" and match.group("tz"):
                report.keep("UTC offset", match.group("tz"))
            return shifter.shift(core)
        if category == "text":
            return texts[scope].get(core)
        report.keep("unchanged cell", core)
        return core

    out: list[str] = []
    for row, record in enumerate(records):
        cells = []
        for column, cell in enumerate(record.cells):
            lead, core, trail = SPACED_RE.fullmatch(cell.value).groups()
            if not core:
                cells.append(cell.raw)
                continue
            if row == layout.header:
                if mask_headers:
                    new = texts["header"].get(core)
                else:
                    report.keep("header", core)
                    new = core
            elif row == layout.units:
                report.keep("units", core)
                new = core
            elif row < preamble_end:
                plan = preamble_plan[(row, column)]
                if plan is None:
                    new = replace(core, "preamble")
                else:
                    prefix, value = plan
                    report.keep("preamble key", prefix.rstrip(" :=\t") or prefix)
                    new = prefix + (replace(value.strip(SPACE), "preamble") if value else "")
            else:
                new = replace(core, f"column {column}")
            value = lead + new + trail
            cells.append('"' + value.replace('"', '""') + '"' if cell.quoted else value)
        out.append(delimiter.join(cells) + record.terminator)
    return Skeleton(bom + "".join(out).encode(codec), codec, report)


def print_report(output: Path, report: Report) -> None:
    """Print where the skeleton went and every piece of text it kept."""
    print(f"Wrote {output}")
    if not report.kept:
        print("No text was kept; every value was replaced.")
        return
    print("Kept text (read this before sharing the skeleton):")
    for role in ("preamble key", "header", "units", "UTC offset", "unchanged cell"):
        items = list(dict.fromkeys(text for kept_role, text in report.kept if kept_role == role))
        if items:
            print(f"  {role}: " + " | ".join(items))
    print("Every other value was replaced.")


def main(argv: Sequence[str] | None = None) -> int:
    """Write the skeleton of one export and print the text it kept."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path, help="delimited text export (CSV, TSV, TXT)")
    parser.add_argument(
        "-o", "--output", type=Path, help="where to write (default: NAME.skeleton.EXT)"
    )
    parser.add_argument("--mask-headers", action="store_true", help="replace header cells too")
    parser.add_argument("--seed", type=int, help="seed for reproducible output")
    args = parser.parse_args(argv)

    source = args.input
    output = args.output or source.with_name(f"{source.stem}.skeleton{source.suffix}")
    if not source.is_file():
        print(f"not a file: {source}", file=sys.stderr)
        return 2
    if output.resolve() == source.resolve():
        print("refusing to overwrite the input; pass another -o PATH", file=sys.stderr)
        return 2
    try:
        skeleton = skeletonize(source.read_bytes(), mask_headers=args.mask_headers, seed=args.seed)
    except SkeletonRefused as error:
        print(f"nothing written: {error}", file=sys.stderr)
        return 2
    output.write_bytes(skeleton.data)
    print_report(output, skeleton.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
