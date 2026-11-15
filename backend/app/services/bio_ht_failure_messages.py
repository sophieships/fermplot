"""Safe causes for a Cedex Bio HT export refused at a row and field."""

from __future__ import annotations

from collections.abc import Callable, Mapping


def bio_ht_message(
    code: str,
    where: str,
    value: str,
    detail: Mapping[str, object],
    quoted: Callable[[object], str],
) -> str | None:
    """Name the field of a Cedex Bio HT export the reader refused."""
    if code == "bio_ht_title_invalid":
        expected = quoted(detail.get("expected", ""))
        return f"{where}: {value} is not {expected}, so the file is not a Cedex Bio HT export."
    supported = detail.get("supported")
    if code == "bio_ht_version_unsupported" and isinstance(supported, list):
        named = ", ".join(quoted(version) for version in supported)
        return f"{where}: software version {value} is not one the reader supports ({named})."
    if code == "bio_ht_code_unknown":
        return f"{where}: {value} is not a code the Cedex Bio HT reader knows."
    if code == "bio_ht_analyte_unmapped":
        return f"{where}: test code {value} is not in the reader's analyte map."
    if code == "bio_ht_unit_missing":
        return f"{where} has no unit, and the reader assumes none."
    if code == "bio_ht_dilution_invalid":
        return f"{where}: {value} is not a dilution written as 1/N."
    return None
