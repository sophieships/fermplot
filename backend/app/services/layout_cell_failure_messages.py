"""Explain refusals on an individual cell of a profiled table."""

from collections.abc import Callable, Mapping

from app.services.bio_ht_failure_messages import bio_ht_message
from app.services.layout_unit_failure_messages import layout_unit_message


def layout_cell_message(
    code: str, where: str, detail: Mapping[str, object], quoted: Callable[[object], str]
) -> str | None:
    """Name the cell and what the reader found there instead of a reading."""
    value, first_value = quoted(detail.get("value", "")), quoted(detail.get("first_value", ""))
    first_row = detail.get("first_row")
    if code == "duplicate_timestamp" and detail.get("previous_row") is not None:
        return (
            f"{where}: a second reading of {quoted(detail.get('channel'))} at "
            f"{detail.get('ts_utc')}, after row {detail['previous_row']}."
        )
    if code == "layout_identifier_changed" and first_row is not None:
        return f"{where}: {value} differs from {first_value} in row {first_row}."
    if code == "layout_several_series" and first_row is not None:
        return (
            f"{where}: series {value} follows series {first_value} from row {first_row}, "
            "and the layout profile selects none."
        )
    if code == "layout_series_key_missing":
        return f"{where} has no series key."
    if code == "layout_tag_missing":
        return f"{where} has no channel tag."
    if code == "layout_sample_code_missing":
        return f"{where} has no sample code."
    if code.startswith("layout_unit_"):
        return layout_unit_message(code, where, detail, quoted)
    if code == "layout_bound_exceeded":
        return f"{where}: {value} is longer than {detail.get('limit')} characters."
    if code == "layout_formula_uncached":
        return f"{where} is a formula with no saved result."
    if code == "layout_cell_error":
        return f"{where} holds the error value {value}."
    if (
        code
        in {
            "layout_cell_type_mismatch",
            "layout_display_scaled",
            "unknown_withdrawal_kind",
            "sample_storage_invalid",
            "sample_volume_invalid",
        }
        and "rule" in detail
    ):
        return f"{where}: {value} {detail['rule']}."
    return bio_ht_message(code, where, value, detail, quoted)
