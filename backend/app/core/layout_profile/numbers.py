"""Decimal and digit-grouping evidence for reviewed tables."""

import re
from collections.abc import Iterable, Mapping, Sequence

from app.core.layout_profile.proposal import Cell
from app.core.numeric_cells import CellReading, read_cell

_GROUPED = {
    decimal: re.compile(
        rf"[+-]?[1-9]\d{{0,2}}(?P<sep>[{other} '\u00a0\u202f])\d{{3}}"
        rf"(?:(?P=sep)\d{{3}})*(?:{re.escape(decimal)}\d+)?(?:[eE][+-]?\d+)?",
        re.ASCII,
    )
    for decimal, other in ((".", ","), (",", "."))
}
NONDETECTS = frozenset({"nd", "n.d.", "n.d", "not detected", "b.d.l.", "bdl", "<lod", "<loq"})


def single_group(text: str, decimal: str) -> bool:
    token = measurement_token(text).lstrip("<>≤≥").strip()
    separator = "," if decimal == "." else "."
    return (
        decimal not in token
        and token.count(separator) == 1
        and _GROUPED[decimal].fullmatch(token) is not None
    )


def ungroup(text: str, decimal: str) -> str:
    """Remove only full, consistent groups of three digits before the decimal point."""
    token = text.strip()
    if token[:1] in {"<", ">", "≤", "≥"}:
        return token[0] + _ungroup_number(token[1:].lstrip(), decimal)
    return _ungroup_number(token, decimal)


def _ungroup_number(token: str, decimal: str) -> str:
    match = _GROUPED[decimal].fullmatch(token)
    return token if match is None else token.replace(match["sep"], "")


def measurement_token(text: str) -> str:
    return text.strip().removesuffix("%").rstrip()


def number_formats(text: str) -> tuple[bool, bool]:
    """Return whether comma and point each work as decimal separators in this value."""
    token = measurement_token(text)
    if token[:1] in {"<", ">", "≤", "≥"}:
        token = token[1:].lstrip()
    comma = _ungroup_number(token, ",")
    point = _ungroup_number(token, ".")
    return (
        "." not in comma and read_cell(comma.replace(",", "."))[0] == CellReading.FINITE,
        read_cell(point)[0] == CellReading.FINITE,
    )


def looks_measured(text: str, decimal: str) -> bool:
    if text.casefold() in NONDETECTS:
        return True
    comma, point = number_formats(text)
    return point if decimal == "." else comma


def decimal_evidence(
    filled: Sequence[Iterable[tuple[int, str]]],
    typed_cells: Mapping[int, frozenset[int]],
    limit: int,
) -> tuple[int, int, dict[str, Cell], list[Cell], list[Cell]]:
    comma_count = point_count = 0
    ambiguous: dict[str, Cell] = {}
    commas: list[Cell] = []
    points: list[Cell] = []
    for position, cells in enumerate(filled):
        typed = typed_cells.get(position, frozenset())
        for index, text in cells:
            if index in typed:
                continue
            if not ("," in text or "." in text):
                continue
            comma, point = number_formats(text)
            if not (comma or point):
                continue
            if comma and point:
                mark = "," if "," in text else "."
                ambiguous.setdefault(mark, Cell(index + 1, position, text))
                evidence = commas if mark == "," else points
            elif comma:
                comma_count += 1
                evidence = commas
            else:
                point_count += 1
                evidence = points
            if len(evidence) < limit:
                evidence.append(Cell(index + 1, position, text))
    return comma_count, point_count, ambiguous, commas, points


_SUFFIX = re.compile(
    r"(?:\s+(?P<scale>[x×]\s*\d+(?:[.,]\d+)?)|(?<=[)\]])\s+(?P<repeat>\d+))$", re.I
)


def header_parts(header: str) -> tuple[str, str | None, str | None]:
    """Separate a display scale and repeat number without changing a reported value."""
    repeat = scale = None
    while match := _SUFFIX.search(header):
        repeat = match["repeat"] or repeat
        scale = match["scale"] or scale
        header = header[: match.start()].strip()
    return header, repeat, scale
