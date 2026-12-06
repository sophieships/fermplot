"""Shift timestamps and durations across exports, in their own format."""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from skeleton_reading import SkeletonRefused
from skeleton_values import ATTEMPTS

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
DAY_MICROSECONDS = 86_400_000_000
DURATION_RE = re.compile(r"(?a)(?P<H>\d+):(?P<M>[0-5]\d):(?P<S>[0-5]\d)(?:(?P<fs>[.,])(?P<f>\d+))?")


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


def pad(number: int, padded: bool) -> str:
    """Write a date or time field, zero-padded when the file pads it."""
    return f"{number:02d}" if padded else str(number)


def fraction_text(microseconds: int, digits: int) -> str:
    """Write the first `digits` fractional-second digits of `microseconds`."""
    return f"{microseconds:06d}"[:digits].ljust(digits, "0")


class TimeShifter:
    """Shared timestamp and duration shifts, written in each token's format."""

    def __init__(
        self,
        tokens: Iterable[str],
        rng: random.Random,
        exclude: set[str],
        clock_checks: Sequence[Callable[[dict[str, str]], bool]] = (),
    ) -> None:
        """Choose shifts under which no token becomes an input value."""
        self.rng = rng
        self.matches = {token: found for token in set(tokens) if (found := time_match(token))}
        self.padding = self._padding()
        self.order = self._slash_order()
        self.year_shift, self.microsecond_shift = 0, 0
        self.part_shift = {"a": 0, "b": 0}
        self.grain = {"date": 1, "ambiguous": 1, "duration": 1}
        for family, match in self.matches.values():
            group = self._group(family)
            if group != "ambiguous" or match.group("H") is not None:
                self.grain[group] = max(self.grain[group], self._grain(match))
        clock_rejected = False
        for _ in range(ATTEMPTS * 4):
            self._choose()
            try:
                shifted = {token: self.shift(token) for token in self.matches}
            except OverflowError:
                continue
            # Not `shifted & exclude`: set intersection skips the `in` of a set subclass.
            if any(text in exclude for text in shifted.values()) or self._keeps_day():
                continue
            if all(check(shifted) for check in clock_checks):
                self.shifted = shifted
                return
            clock_rejected = True
        if clock_rejected:
            raise SkeletonRefused("no shift keeps every time of day on its side of midnight")
        raise SkeletonRefused(
            "no shift moves every timestamp off its own date and every input value"
        )

    def _keeps_day(self) -> bool:
        """Tell whether the date shift keeps some date's month and day."""
        for family, match in self.matches.values():
            if self._group(family) == "date":
                moment = self._parse(family, match)
                shifted = moment + self.offset
                if (shifted.month, shifted.day) == (moment.month, moment.day):
                    return True
        return False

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

    def _group(self, family: str) -> str:
        """Name the tokens that share one shift: durations, both-ways dates or dates."""
        if family == "duration":
            return "duration"
        return "ambiguous" if family == "slashed" and self.order == "unknown" else "date"

    @staticmethod
    def _grain(match: re.Match[str]) -> int:
        """Return the step, in microseconds, of the finest field a token writes."""
        if match.group("H") is None:
            return DAY_MICROSECONDS
        if match.group("S") is None:
            return 60_000_000
        return 10 ** (6 - min(len(match.group("f") or ""), 6))

    def _choose(self) -> None:
        """Draw every shift as a multiple of its group's coarsest step.

        A cell writes a shifted time only to its own precision, so a shift finer than
        another cell's step would truncate that cell and could reverse two rows.
        """
        rng = self.rng
        grain = self.grain["date"]
        within_day = 0
        if grain < DAY_MICROSECONDS:
            within_day = rng.randint(1, DAY_MICROSECONDS // grain - 1) * grain
        self.offset = timedelta(
            days=rng.choice((-1, 1)) * rng.randint(200, 4000), microseconds=within_day
        )
        grain, high = self.grain["duration"], 48 * 3600 * 1_000_000
        durations = [m for family, m in self.matches.values() if family == "duration"]
        if durations:
            room = min(
                10 ** max(len(m.group("H")), 2) * 3600 - 1 - self._duration_seconds(m)
                for m in durations
            )
            if room >= 60:
                high = min(high, room * 1_000_000 - 1)
        # Drawn inside the room, never held at its edge: a fixed shift can keep a field.
        low = 60_000_000 if high >= 120_000_000 else grain
        steps = rng.randint(low // grain, high // grain)
        self.duration_offset = Decimal(steps * grain).scaleb(-6)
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
            for name in ("a", "b"):
                parts = [int(m.group(name)) for m in ambiguous]
                # Parts that are all 10 to 12 do not show whether the file pads; staying
                # there keeps their width.
                lowest = 1 if min(parts) < 10 else 10
                if max(parts) <= 12:
                    self.part_shift[name] = self._nonzero(lowest - min(parts), 12 - max(parts))
            clocks = [self._microsecond_of_day(m) for m in ambiguous if m.group("H") is not None]
            if clocks:
                grain = self.grain["ambiguous"]
                low, high = -(min(clocks) // grain), (DAY_MICROSECONDS - 1 - max(clocks)) // grain
                self.microsecond_shift = self._nonzero(low, high) * grain

    def _nonzero(self, low: int, high: int) -> int:
        """Draw a shift from low to high that is not zero; zero when none is drawn."""
        if low > high:
            return 0
        options = [value for value in (self.rng.randint(low, high) for _ in range(5)) if value]
        return options[0] if options else 0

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

    @classmethod
    def _microsecond_of_day(cls, match: re.Match[str]) -> int:
        fraction = (match.group("f") or "")[:6].ljust(6, "0")
        return cls._second_of_day(match) * 1_000_000 + int(fraction)

    def shift(self, token: str) -> str:
        """Return the shifted form of a timestamp or duration token."""
        family, match = self.matches[token]
        group = self._group(family)
        if group == "duration":
            return self._shift_duration(match)
        if group == "ambiguous":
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
            cased = [
                char.upper() if meridiem[i].isupper() else char for i, char in enumerate(label)
            ]
            text += match.group("apsp") + "".join(cased)
        return text

    def _shift_ambiguous(self, match: re.Match[str]) -> str:
        """Move the day and the month each by one constant and the clock within its day.

        Every date then reads both day-first and month-first, as the file's dates do, and
        keeps its order under either reading; a clock that crossed midnight would not.
        """
        first, second = (
            pad(int(match.group(name)) + shift, self.padding.get(("slashed", name), True))
            for name, shift in self.part_shift.items()
        )
        text = f"{first}/{second}/{int(match.group('y')) + self.year_shift:04d}"
        if match.group("H") is None:
            return text
        return text + match.group("sp") + self._ambiguous_clock(match)

    def _ambiguous_clock(self, match: re.Match[str]) -> str:
        micro = self._microsecond_of_day(match) + self.microsecond_shift
        moment = datetime(2000, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=micro)
        return self._clock("slashed", match, moment)

    def kept(self, token: str) -> list[tuple[str, str]]:
        """Return the parts of a token that its shifted form writes as they were, by role."""
        family, match = self.matches[token]
        group = self._group(family)
        parts = []
        if family == "iso" and match.group("tz"):
            parts.append(("UTC offset", match.group("tz")))
        if group == "ambiguous":
            parts += [
                ("date part", match.group(name))
                for name, shift in self.part_shift.items()
                if not shift
            ]
            if not self.year_shift:
                parts.append(("date part", match.group("y")))
        if match.group("H") is None:
            return parts
        clock = self._clock_text(match)
        if group == "ambiguous" and self._ambiguous_clock(match) == clock:
            return [*parts, ("time of day", clock)]
        return parts + self._below_grain(match, self.grain[group])

    @staticmethod
    def _clock_text(match: re.Match[str]) -> str:
        names = [name for name in ("M", "S", "f", "ap") if name in match.re.groupindex]
        end = max(match.end(name) for name in names if match.group(name) is not None)
        return match.string[match.start("H") : end]

    def _below_grain(self, match: re.Match[str], grain: int) -> list[tuple[str, str]]:
        """Return the fields finer than the shift's step, which a shift leaves as written."""
        if self._grain(match) >= grain:
            return []
        if grain == DAY_MICROSECONDS:
            return [("time of day", self._clock_text(match))]
        if grain == 60_000_000:
            end = match.end("f") if match.group("f") else match.end("S")
            return [("seconds", match.string[match.start("S") : end])]
        return [("fraction", match.group("f")[7 - len(str(grain)) : 6])]
