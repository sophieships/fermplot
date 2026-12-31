"""Column labels that distinguish measurements from units and sample metadata."""

import re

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


def possible_key(header: str, cells: list[tuple[int, str]]) -> bool:
    if SAMPLE_NAME.fullmatch(header) or _STATUS.fullmatch(header):
        return False
    if UNIT_NAME.fullmatch(header):
        # "Unit" also names equipment in multi-reactor exports.
        return header.casefold() == "unit" and not any(_UNIT_TOKEN.search(t) for _, t in cells)
    return True


_CORRECTED = re.compile(
    r"(?:dilution|verdünnung).*(?:applied|corrected|verrechnet|berücksichtigt)", re.I
)


def metadata(name: str) -> bool:
    return bool(SAMPLE_NAME.fullmatch(name) or _CORRECTED.search(name))
