"""Column labels that distinguish measurements from units and sample metadata."""

import re
from collections.abc import Iterable, Sequence

from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal

VALUE_NAME = re.compile(
    r"(?:values?|werte?|val|reading|result|messwert|quantit[ée])(?:\s*[(\[].*[)\]])?", re.IGNORECASE
)
TAG_NAME = re.compile(
    r"tag|variable|parameter|channel|signal|analyte|kanal|compos[ée]", re.IGNORECASE
)
UNIT_NAME = re.compile(
    r"^(?:(?:engineering|eng|display|physical)[ _.-]*)?(?:units?|einheit|unit[ée]s?|uom|eu)$",
    re.IGNORECASE,
)
ROLE_NAME = re.compile(f"{TAG_NAME.pattern}|{UNIT_NAME.pattern}", re.IGNORECASE)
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
_STATUS = re.compile(
    r"^(?:validation|status|quality|inj(?:ection)?\.?|(?:tr|retention time)\s*\(min\))$",
    re.IGNORECASE,
)
_UNIT_TOKEN = re.compile(r"[%°/]|^(?:pH|rpm|vvm|s|min|h|[µmk]?g|m?l|[µmn]?m|au)$", re.I)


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


def summary(header: Sequence[str]) -> bool:
    words = {w for h in header for w in re.findall(r"[a-z]+", h.casefold())}
    return bool(
        words & {"mean", "average"} and words & {"sd", "stdev", "std"} and words & {"n", "count"}
    )


def check_raw(header: Sequence[str], has_time: bool) -> None:
    if summary(header):
        raise LayoutRefusal(
            LAYOUT_NOT_TABULAR,
            "This table contains averages and sample counts. Choose the original readings.",
            {"reason": "summary"},
        )
    if not has_time and any(INSTRUMENT.search(h) for h in header):
        raise LayoutRefusal(
            LAYOUT_NOT_TABULAR,
            "Which column gives sample time? Add sample times and their unit.",
            {"reason": "sample_time"},
        )


_CORRECTED = re.compile(
    r"(?:dilution|verdünnung).*(?:applied|corrected|verrechnet|berücksichtigt)", re.I
)


def metadata(name: str) -> bool:
    return bool(
        _CORRECTED.search(name)
        or _DESCRIPTION.fullmatch(name)
        or INSTRUMENT.search(name)
        or SAMPLE_TYPE.fullmatch(name)
    )
