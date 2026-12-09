"""Replace numbers and text by synthetic values of the same written shape."""

from __future__ import annotations

import random
import re
import string
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

NUMBER_RE = re.compile(r"(?a)([+-]?)(\d+)(?:([.,])(\d+))?(?:([eE][+-]?)(\d+))?")
ATTEMPTS = 60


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
        values = [number[1] for token in tokens if (number := parsed[token]) is not None]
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
    """Placeholders that keep each input character's shape."""

    def __init__(self, rng: random.Random, exclude: set[str]) -> None:
        """Start an empty map with distinct replacements."""
        super().__init__(rng, exclude)
        self.used: set[str] = set()

    def get(self, token: str) -> str:
        """Return the placeholder for `token`, drawing one the first time."""
        if token not in self.mapping:
            candidate = shape_placeholder(token, self.rng)
            attempt = 0
            while candidate == token or candidate in self.exclude or candidate in self.used:
                attempt += 1
                widen = attempt // ATTEMPTS
                if token.isalnum():
                    candidate = shape_placeholder(token + token[-1] * widen, self.rng)
                else:
                    candidate = shape_placeholder(token, self.rng) + "".join(
                        self.rng.choice(string.ascii_lowercase) for _ in range(widen)
                    )
            self.mapping[token] = candidate
            self.used.add(candidate)
        return self.mapping[token]


def has_word_character(text: str) -> bool:
    """Tell whether text holds a word character: a letter, a digit or any non-ASCII one."""
    return any(char.isalnum() or not char.isascii() for char in text)
