"""Safe causes for an assay file refused at a row."""

from __future__ import annotations

from collections.abc import Mapping


def _unit_incompatible_message(detail: Mapping[str, object]) -> str:
    """Name the row a dimension refusal came from, so the file can be corrected."""
    row = detail.get("row")
    analyte = detail.get("analyte")
    unit = detail.get("unit")
    canonical = detail.get("canonical_unit")
    if not all(value is not None for value in (row, analyte, unit, canonical)):
        return "A row reports a unit that cannot be converted to its analyte's unit."
    return (
        f"Row {row} reports {analyte} in {unit}, which cannot be converted to "
        f"{canonical}. Correct the unit and upload the file again."
    )


def assay_message(code: str | None, detail: Mapping[str, object]) -> str | None:
    """Name the rows an assay refusal came from, when it recorded them."""
    if code == "assay_unit_incompatible":
        return _unit_incompatible_message(detail)
    if code == "assay_duplicate_result" and detail.get("previous_row") is not None:
        return (
            f"Rows {detail.get('previous_row')} and {detail.get('row')} repeat "
            f"{detail.get('analyte')} for sample {detail.get('sample_code')}. "
            "Only one result per sample/analyte is supported, including different methods."
        )
    if code == "assay_sample_metadata_conflict" and detail.get("row") is not None:
        existing = detail.get("existing_source_ids")
        sources = existing if isinstance(existing, list) and existing else ["manual metadata"]
        return (
            f"Row {detail.get('row')}: sample {detail.get('sample_code')} conflicts on "
            f"{detail.get('field')} between source {detail.get('data_source_id')} "
            f"and {', '.join(str(source) for source in sources)}. "
            "Reconcile the sample metadata before retrying."
        )
    return None
