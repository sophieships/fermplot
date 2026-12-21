"""Explain unit refusals on an individual cell of a profiled table."""

from collections.abc import Callable, Mapping

from app.core.layout_profile import elapsed_unit_name


def layout_unit_message(
    code: str, where: str, detail: Mapping[str, object], quoted: Callable[[object], str]
) -> str | None:
    """Name the source unit and the scale expected for the selected time or value column."""
    value = quoted(detail.get("value", ""))
    first_row = detail.get("first_row")
    if code == "layout_unit_missing":
        return (
            f"{where} names no unit for {detail.get('metric')}, "
            "and the layout profile declares none."
        )
    if code == "layout_unit_conflict" and detail.get("field") == "time_unit":
        file_unit = elapsed_unit_name(str(detail.get("value")))
        declared = elapsed_unit_name(str(detail.get("declared_unit")))
        if file_unit is None and declared is not None:
            return (
                f"{where} uses {value}, which fermPlot cannot read as a time unit. "
                f"The source profile uses {declared}. "
                "Export elapsed time in seconds, minutes, hours or days and label it accordingly."
            )
        if declared is not None:
            return (
                f"{where} uses {file_unit}. The source profile uses {declared}. "
                "Approve a new source profile revision before uploading this file."
            )
    if code == "layout_unit_conflict":
        return (
            f"{where}: unit {value} differs from {quoted(detail.get('declared_unit'))}, "
            f"the unit the layout profile declares for {detail.get('metric')}."
        )
    if code == "layout_unit_changed" and first_row is not None:
        first_value = quoted(detail.get("first_value", ""))
        return (
            f"{where}: unit {value} differs from {first_value}, the unit of "
            f"{quoted(detail.get('channel'))} in row {first_row}."
        )
    return None
