"""Plan shared replacements before rendering a set of skeletons."""

from __future__ import annotations

import random
import re
from collections.abc import Iterable, Sequence
from decimal import Decimal, getcontext, localcontext
from pathlib import Path

from skeleton_reading import SkeletonRefused
from skeleton_rewrite import Report, Table, header_texts
from skeleton_status import MISSING_MARKERS, NON_FINITE_MARKERS
from skeleton_times import TimeShifter
from skeleton_values import ATTEMPTS, NumberShape, TextColumn, parse_number

RUN = re.compile(r"[^\W_]+")
STEM_PART = re.compile(r"[^_ .-]+")


class SetPlan:
    """One random state, time shift and set of labels for every export in a command."""

    def __init__(
        self,
        tables: Sequence[Table],
        rng: random.Random,
        mask_headers: bool,
        keep_tokens: Sequence[str],
        elapsed_names: Sequence[str] = (),
    ) -> None:
        """Draw shared time shifts and collect the inputs every replacement must avoid."""
        self.rng = rng
        self.mask_headers = mask_headers
        self.keep = {token.strip().casefold() for token in keep_tokens}
        self.markers = MISSING_MARKERS | NON_FINITE_MARKERS | self.keep
        self.elapsed_names = frozenset(elapsed_names)
        columns = [self.elapsed_columns(table) for table in tables]
        missing = self.elapsed_names - {name for found in columns for name in found.values()}
        if missing:
            raise SkeletonRefused(
                f"no header matches --elapsed-column {', '.join(map(repr, sorted(missing)))}"
            )

        exclusion_type = next(
            (type(table.values) for table in tables if type(table.values) is not set), set
        )
        self.exclude = exclusion_type(token for table in tables for token in table.values)
        text_inputs = self.exclude.union(
            *(header_texts(table.cells, table.layout) for table in tables)
        )
        runs = {run for token in text_inputs for run in RUN.findall(token)}
        self.labels = TextColumn(rng, text_inputs | runs)
        self.precision = max(getcontext().prec, 2 * max(map(len, text_inputs), default=0) + 10)
        with localcontext() as context:
            context.prec = self.precision
            tokens = (
                token
                for index, table in enumerate(tables)
                for row in table.cells[table.layout.data_start :]
                for column, token in enumerate(row)
                if column in columns[index]
            )
            self.elapsed = elapsed_replacements(tokens, rng, self.exclude)
            checks = [table.accepts_shift for table in tables if table.accepts_shift is not None]
            self.shifter = TimeShifter(self.exclude, rng, self.exclude, checks)

    def elapsed_columns(self, table: Table) -> dict[int, str]:
        """Return the positions and original names of the declared elapsed columns."""
        return {
            column: text
            for column, text in enumerate(table.headers)
            if isinstance(text, str) and text in self.elapsed_names
        }

    def text(self, token: str, report: Report | None = None) -> str:
        """Replace text, sharing an identifier's runs with other cells and file names."""
        if any(c.isspace() or (not c.isascii() and not c.isalnum()) for c in token):
            return self.labels.get(token)
        if not RUN.search(token):
            return self.labels.get(token)

        def replace(match: re.Match[str]) -> str:
            run = match[0]
            if report is not None and run.casefold() in self.keep:
                report.keep("status word", run)
                return run
            return self.labels.get(run)

        return RUN.sub(replace, token)

    def output_path(self, source: Path) -> Path:
        """Return the default output path using labels already replaced in the set."""

        def replace(match: re.Match[str]) -> str:
            part = match[0]
            if not part.isalnum() or part.casefold() in self.keep:
                return part
            return self.labels.mapping.get(part, part)

        stem = STEM_PART.sub(replace, source.stem)
        return source.with_name(f"{stem}.skeleton{source.suffix}")


def elapsed_replacements(
    tokens: Iterable[str], rng: random.Random, exclude: set[str]
) -> dict[str, str]:
    """Translate plain elapsed numbers by one nonzero multiple of their coarsest step."""
    parsed = {}
    for token in dict.fromkeys(tokens):
        number = parse_number(token)
        if number is None:
            continue
        if number[0].exponent:
            raise SkeletonRefused(f"elapsed value {token!r} must be a plain decimal number")
        parsed[token] = number
    if not parsed:
        return {}

    step = Decimal(1).scaleb(-min(shape.frac_len for shape, _ in parsed.values()))
    values = {value for _, value in parsed.values()}
    for _ in range(ATTEMPTS):
        offset = rng.randint(1, max(10_000, 2 * len(values))) * step
        if any(value + offset in values for value in values):
            continue
        shifted = {
            token: render_elapsed(shape, value + offset) for token, (shape, value) in parsed.items()
        }
        if not any(text in exclude for text in shifted.values()):
            return shifted
    raise SkeletonRefused("no offset moves every elapsed time off the input values")


def render_elapsed(shape: NumberShape, value: Decimal) -> str:
    """Write an elapsed value at its original decimals and with its original padding."""
    sign = "-" if value < 0 else "+" if shape.sign == "+" else ""
    whole, _, fraction = f"{abs(value):.{shape.frac_len}f}".partition(".")
    if shape.padded:
        whole = whole.zfill(shape.int_len)
    return sign + whole + shape.separator + fraction
