"""Parser for the ambr250 ``VariableIdentifiers.txt`` channel catalog (Format Version 2.0)."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from app.core.ambr.refusal import AmbrRefusal

CATALOG_HEADER = "Variable identifiers, Format Version 2.0"
_BLOCK_START = "START_VARIABLE_ID_VERSION_1"
_BLOCK_END = "END_VARIABLE_ID"
_FIELD_LINE = re.compile(r"^(?P<field>[A-Z][A-Z0-9_]*)=(?P<value>.*)$")
_DEFINING_FIELDS = ("NAME", "UNITS", "MODE", "DATATYPE", "ROLE")


@dataclass(frozen=True)
class ChannelDefinition:
    """The fields of one catalog KEY that decide how its history is read.

    Attributes:
        key: The VariableKey, as written on line 3 of each history member.
        name: ``NAME``, or None when the block has none.
        units: ``UNITS`` verbatim, or None when the block has none.
        mode: ``MODE``, for example ``Continuous`` or ``ExtendPointsForward``.
        datatype: ``DATATYPE``: ``double``, ``int``, ``bool`` or ``string``.
        role: ``ROLE``, for example ``PresentValue``, ``Property`` or ``Setpoint``.
        flags: Bare lines without ``=``, such as ``No present value``.
    """

    key: str
    name: str | None
    units: str | None
    mode: str | None
    datatype: str | None
    role: str | None
    flags: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Catalog:
    """A parsed catalog: one definition per KEY, or the fields its variants disagree on.

    Attributes:
        definitions: KEY to its single definition.
        conflicts: KEY to the defining fields on which its blocks disagree.
        occurrences: KEY to the number of blocks that carry it.
    """

    definitions: dict[str, ChannelDefinition]
    conflicts: dict[str, tuple[str, ...]]
    occurrences: dict[str, int]


def _refuse(message: str, **context: object) -> AmbrRefusal:
    return AmbrRefusal("ambr_catalog_invalid", message, dict(context))


def _definition(lines: list[str], line_number: int) -> ChannelDefinition:
    values: dict[str, str] = {}
    keys: list[str] = []
    flags: set[str] = set()
    for line in lines:
        match = _FIELD_LINE.match(line)
        if match is None:
            flags.add(line)
            continue
        name, value = match["field"], match["value"]
        if name == "KEY":
            keys.append(value)
            continue
        earlier = values.setdefault(name, value)
        if name in _DEFINING_FIELDS and earlier != value:
            raise _refuse(
                f"Catalog block at line {line_number} gives {name} as both {earlier!r} and "
                f"{value!r}",
                line=line_number,
                field=name,
                values=[earlier, value],
            )
    if len(keys) != 1:
        raise _refuse(
            f"Catalog block at line {line_number} has {len(keys)} KEY fields",
            line=line_number,
        )
    return ChannelDefinition(
        key=keys[0],
        name=values.get("NAME"),
        units=values.get("UNITS"),
        mode=values.get("MODE"),
        datatype=values.get("DATATYPE"),
        role=values.get("ROLE"),
        flags=frozenset(flags),
    )


def _conflicting_fields(variants: list[ChannelDefinition]) -> tuple[str, ...]:
    first = variants[0]
    differing = [
        name
        for name in _DEFINING_FIELDS
        if any(getattr(v, name.lower()) != getattr(first, name.lower()) for v in variants)
    ]
    if any(v.flags != first.flags for v in variants):
        differing.append("flags")
    return tuple(differing)


def parse_catalog(data: bytes) -> Catalog:
    """Parse catalog bytes, collapsing repeated KEY blocks that define the same channel.

    Blocks of one KEY that differ only outside the defining fields (``DESCRIPTION``,
    ``GROUP``, ``TAGS`` and the like) are one definition. Blocks that differ in ``NAME``,
    ``UNITS``, ``MODE``, ``DATATYPE``, ``ROLE`` or their bare flags make that KEY a conflict.

    Raises:
        AmbrRefusal: ``ambr_catalog_format_unsupported`` for another format version,
            ``ambr_catalog_invalid`` for text outside the block grammar or a block that
            gives one defining field two values.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _refuse("Catalog is not UTF-8 text", offset=exc.start) from exc
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    if lines[0] != CATALOG_HEADER:
        raise AmbrRefusal(
            "ambr_catalog_format_unsupported",
            f"Catalog header is {lines[0][:80]!r}, expected {CATALOG_HEADER!r}",
            {"header": lines[0][:200]},
        )

    by_key: dict[str, list[ChannelDefinition]] = defaultdict(list)
    block: list[str] | None = None
    block_start = 0
    for number, line in enumerate(lines[1:], start=2):
        if block is None:
            if line == _BLOCK_START:
                block, block_start = [], number
            elif line:
                raise _refuse(f"Catalog line {number} is outside a block", line=number)
        elif line == _BLOCK_END:
            definition = _definition(block, block_start)
            by_key[definition.key].append(definition)
            block = None
        elif line == _BLOCK_START:
            raise _refuse(f"Catalog block at line {block_start} is not closed", line=block_start)
        else:
            block.append(line)
    if block is not None:
        raise _refuse(f"Catalog block at line {block_start} is not closed", line=block_start)

    definitions: dict[str, ChannelDefinition] = {}
    conflicts: dict[str, tuple[str, ...]] = {}
    for key, variants in by_key.items():
        differing = _conflicting_fields(variants)
        if differing:
            conflicts[key] = differing
        else:
            definitions[key] = variants[0]
    return Catalog(
        definitions=definitions,
        conflicts=conflicts,
        occurrences={key: len(variants) for key, variants in by_key.items()},
    )
