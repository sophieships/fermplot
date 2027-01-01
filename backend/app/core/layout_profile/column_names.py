"""Column labels that distinguish measurements from units and sample metadata."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal

VALUE_NAME = re.compile(
    r"(?:values?|werte?|val|reading|result|messwert|quantit[ée])(?:\s*[(\[].*[)\]])?", re.IGNORECASE
)
TAG_COLUMN = re.compile(r"tag(?:[ _-]?(?:name|id))?", re.I)
TAG_NAME = re.compile(
    rf"(?<![a-z]){TAG_COLUMN.pattern}(?![a-z])|variable|parameter|channel|signal|analyte|kanal|compos[ée]",
    re.IGNORECASE,
)
UNIT_NAME = re.compile(
    r"^(?:(?:engineering|eng|display|physical)[ _.-]*)?(?:units?|einheit|unit[ée]s?|uom|eu)$",
    re.IGNORECASE,
)
COMMENT_NAME = re.compile(r"comment|note|remark|bemerkung|kommentar|bemærkning", re.IGNORECASE)
VESSEL_NAME = re.compile(
    r"^(?:vessel|flask|well|batch|fermenter|reactor|tank|bioreactor|plate|"
    r"kolben|reaktor|cuve|fermenteur)(?:[ _.-]*(?:id|no|name|number|nr|code|#)\.?)?$",
    re.I,
)
SAMPLE_NAME = re.compile(
    r"^(?:sample|specimen|bottle|tube|vial|probe[n]?|[ée]chantillon|prøve)"
    r"(?:[ _.-]*(?:name|code|id|no|number|nr|#)\.?)?$",
    re.IGNORECASE,
)
STATE_NAME = re.compile(
    r"^(?:(?:process|run|culture)[ _-]*)?(?:phase|stage|step|mode|operator|analyst|shift)"
    r"(?:[ _-]*(?:name|id|no|number))?$|"
    r"^(?:.*[ _-])?(?:valve|pump)(?:[ _-]*\d+)?(?:[ _-]*(?:state|status|mode|on/off))?$",
    re.I,
)
_STATUS = re.compile(
    r"^(?:quality|inj(?:ection)?\.?|(?:tr|retention time)\s*\(min\))$",
    re.IGNORECASE,
)
_UNIT_TOKEN = re.compile(r"[%°/]|^(?:pH|rpm|vvm|s|min|h|[µmk]?g|m?l|[µmn]?m|au)$", re.I)


def sample_columns(names: Sequence[str]) -> list[int]:
    """Use the leaf of a grouped heading to identify the specimen column."""
    return [
        p
        for p, name in enumerate(names)
        if SAMPLE_NAME.fullmatch(name.rsplit(" / ", 1)[-1].strip())
    ]


def explicit_tag(header: str) -> bool:
    return TAG_COLUMN.fullmatch(header) is not None


def possible_key(header: str, cells: Iterable[tuple[int, str]]) -> bool:
    if _STATUS.fullmatch(header):
        return False
    if UNIT_NAME.fullmatch(header):
        # "Unit" also names equipment in multi-reactor exports.
        return header.casefold() == "unit" and not any(_UNIT_TOKEN.search(t) for _, t in cells)
    return True


INSTRUMENT = re.compile(
    r"(?<![a-z])(?:(?:acquisition|integration|retention)[ _-]*time|run[ _-]*duration|tr\s*\(min\))",
    re.I,
)
SAMPLE_TYPE = re.compile(r"^(?:(?:sample|well)[ _-]?type|class|role|kind|type)$", re.I)
_DESCRIPTION = re.compile(r"^(?:tag[ _-]?)?(?:description|desc)$", re.I)


def count_columns(header: Sequence[str]) -> list[int]:
    words = {w for h in header for w in re.findall(r"[a-z]+", h.casefold())}
    if words & {"mean", "average", "avg"} and words & {"sd", "stdev", "std"}:
        return [
            p for p, h in enumerate(header) if h.strip().casefold() in {"n", "count", "replicates"}
        ]
    return []


def _replicates(cells: Iterable[tuple[int, str]]) -> bool:
    found = False
    for _, text in cells:
        match = re.fullmatch(r"([0-9]{1,4})(?:[.,]0+)?", text)
        if match is None or not 0 < int(match[1]) <= 1000:
            return False
        found = True
    return found


def check_raw(header: Sequence[str], filled: Sequence[Iterable[tuple[int, str]]]) -> None:
    for p in count_columns(header):
        if _replicates(filled[p]):
            raise LayoutRefusal(
                LAYOUT_NOT_TABULAR,
                "This table contains averages and sample counts. Choose the original readings.",
                {"reason": "summary"},
            )


CORRECTED = re.compile(
    r"(?:dilution|verdünnung).*(?:applied|corrected|verrechnet|berücksichtigt)", re.I
)


def metadata(name: str) -> bool:
    return bool(
        CORRECTED.search(name)
        or _DESCRIPTION.fullmatch(name)
        or INSTRUMENT.search(name)
        or SAMPLE_TYPE.fullmatch(name)
    )
