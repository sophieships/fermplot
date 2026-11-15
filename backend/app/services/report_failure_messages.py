"""Safe causes for an analyser report refused at a line, or for a line it lacks."""

from __future__ import annotations

from collections.abc import Callable, Mapping

REPORT_FAILURE_MESSAGES: Mapping[str, str] = {
    "report_format_unknown": "The file is not an analyser report the chosen reader supports.",
    "report_key_missing": "The analyser report lacks a line the reader reads.",
    "report_key_repeated": "The analyser report states one key twice.",
    "report_key_unknown": "The analyser report holds a key the reader does not know.",
    "report_line_invalid": "The analyser report holds a line that is not a key and a value.",
    "report_result_unmapped": "An analyser report result is not in the reader's analyte map.",
    "report_unit_missing": "An analyser report result states no unit.",
    "report_value_unexpected": "An analyser report line holds a value the reader refuses.",
}


def report_message(
    code: str, detail: Mapping[str, object], quoted: Callable[[object], str]
) -> str | None:
    """Name the row, key and value of an analyser report refusal, or the line it lacks."""
    rule = detail.get("rule")
    if code not in REPORT_FAILURE_MESSAGES or rule is None:
        return None
    if detail.get("row") is None:
        return f"The file has no {quoted(detail.get('key', ''))} line, so {rule}."
    return (
        f"Row {detail['row']}, column {quoted(detail.get('column', ''))}: "
        f"{quoted(detail.get('value', ''))} {rule}."
    )
