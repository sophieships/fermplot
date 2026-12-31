"""Safe causes for an assay file refused at a row."""

from __future__ import annotations

from collections.abc import Mapping

from app.core.assay_rows import ASSAY_REPEAT_FIELDS
from app.core.layout_profile import echo
from app.services.assay_samples import CORRECTABLE_SAMPLE_FIELDS

_NO_SPECIES = {
    "metric_species_missing": "{analyte} names no species",
    "species_formula_missing": "species {species} has none",
    "reported_as_not_convertible": (
        "a mole of the species of {analyte} does not hold one mole of {species}"
    ),
}


def _unit_incompatible_message(detail: Mapping[str, object]) -> str:
    """Name the row and unit involved in an assay unit refusal."""
    row = detail.get("row")
    analyte = detail.get("analyte")
    rejected = detail.get("rejected_unit")
    if row is not None and analyte is not None and rejected is not None:
        return (
            f"Row {row} cannot be imported for {analyte} because the unit catalog rejects "
            f"{rejected}. Correct the unit catalog before uploading the file again."
        )
    unit = detail.get("unit")
    canonical = detail.get("canonical_unit")
    if detail.get("reason") == "ammonium_mass_basis" and all(
        value is not None for value in (row, analyte, unit)
    ):
        return (
            f"Row {row} reports ammonium in {unit} under the {analyte} metric. "
            "Convert the ammonium concentration to mmol/L before uploading again."
        )
    if not all(value is not None for value in (row, analyte, unit, canonical)):
        return "A row reports a unit that cannot be converted to its analyte's unit."
    cause = _NO_SPECIES.get(str(detail.get("reason")))
    if cause is not None:
        why = cause.format(analyte=analyte, species=detail.get("species"))
        return (
            f"Row {row} reports {analyte} in {unit}, which converts to {canonical} only "
            f"through a species formula, and {why}. Correct the unit and upload the file again."
        )
    return (
        f"Row {row} reports {analyte} in {unit}, which cannot be converted to "
        f"{canonical}. Correct the unit and upload the file again."
    )


def duplicate_assay_message(detail: Mapping[str, object]) -> str:
    """Explain which rows occupy the same assay repeat identity."""
    message = (
        f"Rows {detail['previous_row']} and {detail['row']} repeat "
        f"{detail['analyte']} for sample {detail['sample_code']}."
    )
    shared = [
        f"{field} {'blank' if detail[field] is None else repr(detail[field])}"
        for field in ASSAY_REPEAT_FIELDS
        if field in detail
    ]
    if shared:
        message += f" Shared repeat fields are {', '.join(shared)}."
    return message + " Which row counts? Keep that row or label the repeats and upload again."


def invalid_assay_repeat_message(detail: Mapping[str, object]) -> str:
    """Name the repeat cell that failed validation and the rule it broke."""
    return (
        f"Row {detail['row']}: {detail['field']} {echo(str(detail['value']))!r} {detail['rule']}."
    )


def assay_message(code: str | None, detail: Mapping[str, object]) -> str | None:
    """Name the rows an assay refusal came from, when it recorded them."""
    if code == "assay_unit_incompatible":
        return _unit_incompatible_message(detail)
    if code == "assay_corrected_result_conflict":
        return corrected_assay_conflict_message(detail.get("corrected_results"))
    if code == "assay_duplicate_result" and detail.get("previous_row") is not None:
        return duplicate_assay_message(detail)
    if (
        code == "assay_csv_invalid"
        and detail.get("field") in ASSAY_REPEAT_FIELDS
        and detail.get("rule") is not None
    ):
        return invalid_assay_repeat_message(detail)
    if code == "assay_csv_invalid" and detail.get("reason") == "quote_unterminated":
        return (
            f"The record starting on row {detail.get('row')} has a quoted cell that never "
            "closes. Close or remove the quote and upload the file again."
        )
    if code == "assay_csv_invalid" and detail.get("reason") == "quote_misplaced":
        return (
            f"The record starting on row {detail.get('row')} continues onto a later row and "
            "has a missing or misplaced quote. Correct the quotes and upload the file again."
        )
    if code == "assay_sample_metadata_conflict" and detail.get("row") is not None:
        existing = detail.get("existing_source_ids")
        sources = existing if isinstance(existing, list) and existing else ["manual metadata"]
        field = str(detail.get("field"))
        resolution = (
            "If the stored value is wrong, use Correct sample in the run's Assays tab."
            if field in CORRECTABLE_SAMPLE_FIELDS
            else "Reconcile the sample metadata before retrying."
        )
        return (
            f"Row {detail.get('row')}: sample {detail.get('sample_code')} conflicts on "
            f"{field} between source {detail.get('data_source_id')} "
            f"and {', '.join(str(source) for source in sources)}. "
            f"{resolution}"
        )
    return None


def corrected_assay_conflict_message(results: object) -> str:
    """Point a scientist to the corrections that conflict with the replacement."""
    names = f" for {', '.join(map(str, results))}" if isinstance(results, list) and results else ""
    return (
        f"The replacement differs from the corrected assay results{names}. "
        "Use Correct result in the run's Assays tab to match the file, "
        "or keep the correction and leave the source in place."
    )
