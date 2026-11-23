"""Safe user-facing causes for the stable ingestion failure codes.

Everything a client is shown about a failed ingestion is built here. Exception
text is not: it carries server paths, SQL statements and bound parameters, and it
reaches clients through both `GET /ingestions/{job_id}` and the warning a duplicate
upload of a failed file returns.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from app.core.layout_profile.refusal import listed_rows
from app.services.ambr_failure_messages import AMBR_FAILURE_MESSAGES
from app.services.bio_ht_failure_messages import bio_ht_message
from app.services.block_failure_messages import BLOCK_FAILURE_MESSAGES, block_message
from app.services.report_failure_messages import REPORT_FAILURE_MESSAGES, report_message
from app.services.workbook_failure_messages import workbook_message

GENERIC_FAILURE_MESSAGE = (
    "Ingestion could not be completed. Retry later or contact an administrator."
)

SAFE_FAILURE_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        **AMBR_FAILURE_MESSAGES,
        "bio_ht_analyte_unmapped": ("A Cedex Bio HT test code is not in the reader's analyte map."),
        "bio_ht_code_unknown": "A Cedex Bio HT row holds a code the reader does not know.",
        "bio_ht_dilution_invalid": "A Cedex Bio HT dilution is not written as 1/N.",
        "bio_ht_field_count": "A Cedex Bio HT row has the wrong number of fields.",
        "bio_ht_title_invalid": "The file is not a Cedex Bio HT export.",
        "bio_ht_unit_missing": "A Cedex Bio HT result has no unit.",
        "bio_ht_version_unsupported": (
            "The Cedex Bio HT export is from a software version the reader does not support."
        ),
        **REPORT_FAILURE_MESSAGES,
        **BLOCK_FAILURE_MESSAGES,
        "channel_token_collision": (
            "Two source channels share one channel token with different descriptions."
        ),
        "assay_csv_encoding_invalid": "The assay file is not valid UTF-8 text.",
        "assay_csv_invalid": "The assay file could not be processed.",
        "assay_header_duplicate": "The assay file repeats a column heading.",
        "assay_header_empty": "The assay file has a blank column heading.",
        "assay_duplicate_result": "The file repeats a result for one sample and analyte.",
        "assay_sample_metadata_conflict": "A sample conflicts with existing source metadata.",
        "time_inconsistent": "A sample's hours and timestamp disagree.",
        "attempt_lease_expired": "The worker running this ingestion stopped.",
        "scientific_catalogue_changed": (
            "Metric or unit definitions changed during ingestion. The attempt can be retried."
        ),
        "run_origin_changed": (
            "The run's time origin changed during ingestion. The attempt can be retried."
        ),
        "clock_restart": "The file has a time that is earlier than the time above it.",
        "csv_column_before_time": (
            "The file has a column with readings before its first time column."
        ),
        "csv_parse_invalid": "The file could not be read as CSV.",
        "csv_time_column_missing": "The file has no 'Time (h)' or 'Timestamp' column.",
        "curation_failed": "A curation step could not be completed.",
        "duplicate_timestamp": ("The file reports one metric twice at the same instant."),
        "upload_destination_unavailable": (
            "The planned destination or upload authority changed. "
            "Upload again with the current destination."
        ),
        "invalid_worker_payload": (
            "This ingestion was queued with a request the worker cannot run."
        ),
        "layout_bound_exceeded": "The file exceeds a limit of the layout profile reader.",
        "layout_cell_error": "The workbook has an error value where a reading belongs.",
        "layout_cell_outside_table": "The sheet has content beside the profile's table.",
        "layout_cell_type_mismatch": (
            "The workbook has a cell whose type does not fit its column."
        ),
        "layout_container_mismatch": (
            "The file's type is not the one its layout profile reads."
        ),
        "layout_display_scaled": "The workbook shows a number in a format that scales it.",
        "layout_elapsed_hms_invalid": "The file has an elapsed time that is not h:mm:ss.",
        "layout_formula_uncached": "The workbook has a formula with no saved result.",
        "layout_header_cell_unnamed": (
            "The file's header row has a cell the layout profile does not name."
        ),
        "layout_header_not_found": "No row of the file matches the layout profile's header.",
        "layout_header_repeated": (
            "More than one row of the file holds the layout profile's header."
        ),
        "layout_identifier_changed": "An identifier column holds more than one value.",
        "layout_merged_data_cell": "The sheet has merged cells among its readings.",
        "layout_sample_code_missing": "The file has a row with no sample code.",
        "layout_series_key_missing": "The file has a row with no series key.",
        "layout_several_series": (
            "The file holds more than one series, and the layout profile selects none."
        ),
        "layout_sheet_not_found": ("The workbook has no worksheet with the profile's sheet name."),
        "layout_sheet_transposed": "The sheet's table runs across rows, not down columns.",
        "layout_tag_missing": "The file has a row with no channel tag.",
        "layout_unit_changed": "A channel's unit changes partway through the file.",
        "layout_unit_conflict": (
            "A column's unit in the file differs from the unit its profile declares."
        ),
        "layout_unit_missing": (
            "An analyte column has no unit in the file or in the layout profile."
        ),
        "layout_unread_text_absent": (
            "No row of the file holds a text the layout profile leaves unread."
        ),
        "layout_workbook_format_unsupported": (
            "Only .xlsx workbooks can be read. Save the file as .xlsx and upload it again."
        ),
        "layout_workbook_invalid": "The file is not an xlsx workbook that can be read.",
        "layout_workbook_profile_required": (
            "An .xlsx workbook is read only with a layout profile."
        ),
        "no_columns_matched_metric_catalog": ("No uploaded columns matched the metric catalog."),
        "no_rows_parsed": "No measurement rows could be read from the file.",
        "non_finite_value": "The file contains a value that is not a finite number.",
        "remap_metric_reprocess_failed": (
            "Reprocessing after the metric change could not be completed."
        ),
        "source_checksum_mismatch": (
            "The retained source file no longer matches the uploaded file."
        ),
        "source_file_missing": "The retained source file is unavailable.",
        "source_read_failed": "The retained source file could not be read.",
        "source_profile_rules_stale": (
            "A channel rule names a metric or unit that changed after the source profile "
            "was reviewed; review the profile again."
        ),
        "source_interpretation_unsupported": (
            "This deployment cannot reproduce the parser settings this upload was read with."
        ),
        "timestamp_ambiguous_local_time": (
            "The file has a local time that occurs twice on a clock change."
        ),
        "timestamp_format_invalid": ("The file has a timestamp that is not an ISO-8601 instant."),
        "timestamp_locale_ambiguous": (
            "The file has a numeric date whose day and month order is ambiguous."
        ),
        "timestamp_nonexistent_local_time": (
            "The file has a local time that does not exist on a clock change."
        ),
        "time_missing": "The file has a reading with no time.",
        "time_not_numeric": "The file has a 'Time (h)' cell that is not a number.",
        "timestamp_timezone_required": (
            "The file has a timestamp with no time zone, and none was supplied."
        ),
        "unknown_analyte": "A row names an analyte that is not in the metric catalog.",
        "unknown_unit": "A row names a unit symbol the unit catalog does not define.",
        "value_not_numeric": "The file has a reading that is not a number.",
    }
)

# A cell's text comes from the uploaded file, so a message quotes at most this much of it.
QUOTED_TEXT_LIMIT = 60


def _assay_unit_incompatible_message(detail: Mapping[str, object]) -> str:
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


def _quoted(text: object) -> str:
    """Quote a cell or header from the file, cut to ``QUOTED_TEXT_LIMIT`` characters."""
    value = str(text)
    if len(value) > QUOTED_TEXT_LIMIT:
        value = value[:QUOTED_TEXT_LIMIT] + "…"
    return f"'{value}'"


def _named_refusal_message(code: str, detail: Mapping[str, object]) -> str | None:
    """Name the row, column and text a parse refusal came from, when it recorded them."""
    headers = detail.get("headers")
    if code == "csv_time_column_missing" and isinstance(headers, list):
        named = ", ".join(_quoted(header) for header in headers)
        return f"The file has no 'Time (h)' or 'Timestamp' column. Its headers are {named}."
    if code == "csv_column_before_time" and detail.get("column") is not None:
        return (
            f"Column {_quoted(detail['column'])} comes before the first 'Time (h)' or "
            "'Timestamp' column, so its readings have no time."
        )
    if code == "layout_unit_conflict" and detail.get("row") is None and "rule" in detail:
        return (
            f"Column {_quoted(detail.get('column'))}: unit {_quoted(detail.get('value'))} "
            f"{detail['rule']}."
        )
    if code == "non_finite_value" and detail.get("canonical_unit") is not None:
        return _unconvertible_message(detail)
    whole = (
        block_message(code, detail, _quoted)
        or _whole_file_message(code, detail)
        or workbook_message(code, detail, _quoted)
        or report_message(code, detail, _quoted)
    )
    if whole is not None:
        return whole
    row, column = detail.get("row"), detail.get("column")
    if row is None or column is None:
        return None
    place = f"Row {row}" if detail.get("cell") is None else f"Cell {detail['cell']}"
    where = f"{place}, column {_quoted(column)}"
    rule = detail.get("rule")
    if code.startswith("timestamp_") and rule is not None:
        return f"{where}: timestamp {_quoted(detail.get('value'))} {rule}."
    if code == "non_finite_value":
        return f"{where}: {_quoted(detail.get('value'))} is not a finite number."
    if code == "value_not_numeric":
        return f"{where}: {_quoted(detail.get('value'))} is not a number."
    if code in {"time_not_numeric", "layout_elapsed_hms_invalid"} and rule is not None:
        return f"{where}: {_quoted(detail.get('value'))} {rule}."
    if code == "time_not_numeric":
        return f"{where}: {_quoted(detail.get('value'))} is not a number of hours."
    if code == "time_missing" and detail.get("value_column") is not None:
        return f"{where} has no time for the reading in column {_quoted(detail['value_column'])}."
    if code == "clock_restart" and detail.get("previous_row") is not None:
        return (
            f"{where}: time {_quoted(detail.get('value'))} is earlier than "
            f"{_quoted(detail.get('previous_value'))} in row {detail['previous_row']}."
        )
    if code == "time_inconsistent":
        return (
            f"{where}: {detail.get('value')} h, but its timestamp is "
            f"{detail.get('timestamp_hours')} h after the run origin."
        )
    return _layout_cell_message(code, where, detail)


def _unconvertible_message(detail: Mapping[str, object]) -> str:
    """Name the cell, or the channel and time, whose value its canonical unit cannot hold.

    A time-series reading has no row to name: its stored row index counts rows differently
    for each reader, and a long table's channel is a tag, not a column.
    """
    if detail.get("row") is not None:
        where = f"Row {detail['row']}, column {_quoted(detail.get('column'))}"
    else:
        time = detail.get("time")
        at = "" if time is None else f" at time {_quoted(time)}"
        where = f"Channel {_quoted(detail.get('channel'))}{at}"
    return (
        f"{where}: {_quoted(detail.get('value'))} {detail.get('unit')} is too large to "
        f"convert to {detail['canonical_unit']}."
    )


def _whole_file_message(code: str, detail: Mapping[str, object]) -> str | None:
    """Name the header, line or bound a layout profile read refused the file at."""
    row = detail.get("row")
    failure = detail.get("failure")
    if code == "csv_parse_invalid" and failure == "decode":
        return (
            f"The file does not decode as {detail.get('encoding')} at byte {detail.get('offset')}."
        )
    position = detail.get("column_position")
    if code == "csv_parse_invalid" and failure == "nul_character" and isinstance(position, int):
        column = detail.get("column")
        cell = f"cell {position + 1}" if column is None else f"column {_quoted(column)}"
        return f"Row {row}, {cell} holds a NUL character."
    if code == "csv_parse_invalid" and row is not None and "column" not in detail:
        if failure == "line_break_in_field":
            return f"Row {row} has a quoted cell that continues onto the next line."
        if failure == "field_count":
            return (
                f"Row {row} has {detail.get('fields')} cells, but the header has "
                f"{detail.get('header_fields')}."
            )
        return f"Row {row} could not be split into cells."
    if code == "bio_ht_field_count" and row is not None:
        return (
            f"Row {row} has {detail.get('fields')} fields, but a Cedex Bio HT row of this "
            f"version has {detail.get('expected')}."
        )
    if code == "layout_unread_text_absent" and detail.get("text") is not None:
        return (
            f"No row of the file holds {_quoted(detail['text'])} in column "
            f"{_quoted(detail.get('column'))}, a text the layout profile leaves unread."
        )
    header = detail.get("header")
    if code == "layout_header_not_found" and isinstance(header, list) and header:
        return (
            f"No row of the file matches the layout profile's header of "
            f"{detail.get('header_count')} cells, starting {_quoted(header[0])}."
        )
    rows, count = detail.get("rows"), detail.get("row_count")
    if code == "layout_header_repeated" and isinstance(rows, list) and len(rows) > 1:
        total = count if isinstance(count, int) else len(rows)
        return f"Rows {listed_rows(rows, total)} hold the layout profile's header."
    if code == "layout_header_cell_unnamed" and row is not None and isinstance(position, int):
        return (
            f"Row {row} has the layout profile's header, then cell {position + 1} "
            f"{_quoted(detail.get('value'))}, which the profile does not name."
        )
    bound, limit, found = detail.get("bound"), detail.get("limit"), detail.get("found")
    if code != "layout_bound_exceeded" or "column" in detail:
        return None
    if bound == "bytes":
        return f"The file is {found} bytes, over the limit of {limit}."
    if bound == "records":
        return f"The file has more than {limit} readings."
    if bound == "line_chars" and row is not None:
        return f"Row {row} has {found} characters, over the limit of {limit}."
    if bound == "columns" and row is not None:
        return f"Row {row} has {found} cells, over the limit of {limit}."
    return None


def _layout_cell_message(code: str, where: str, detail: Mapping[str, object]) -> str | None:
    """Name the cell, and the earlier row it disagrees with, of a layout profile refusal."""
    value, first_value = _quoted(detail.get("value", "")), _quoted(detail.get("first_value", ""))
    first_row = detail.get("first_row")
    if code == "duplicate_timestamp" and detail.get("previous_row") is not None:
        return (
            f"{where}: a second reading of {_quoted(detail.get('channel'))} at "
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
    if code == "layout_unit_missing":
        return (
            f"{where} names no unit for {detail.get('metric')}, "
            "and the layout profile declares none."
        )
    if code == "layout_unit_conflict":
        return (
            f"{where}: unit {value} differs from {_quoted(detail.get('declared_unit'))}, "
            f"the unit the layout profile declares for {detail.get('metric')}."
        )
    if code == "layout_unit_changed" and first_row is not None:
        return (
            f"{where}: unit {value} differs from {first_value}, the unit of "
            f"{_quoted(detail.get('channel'))} in row {first_row}."
        )
    if code == "layout_bound_exceeded":
        return f"{where}: {value} is longer than {detail.get('limit')} characters."
    if code == "layout_formula_uncached":
        return f"{where} is a formula with no saved result."
    if code == "layout_cell_error":
        return f"{where} holds the error value {value}."
    if code in {"layout_cell_type_mismatch", "layout_display_scaled"} and "rule" in detail:
        return f"{where}: {value} {detail['rule']}."
    return bio_ht_message(code, where, value, detail, _quoted)


def safe_failure_message(code: str | None, detail: Mapping[str, object]) -> str:
    """Return the public cause for one stable failure code and its safe context."""
    if code is not None:
        named = _named_refusal_message(code, detail)
        if named is not None:
            return named
    if code == "assay_unit_incompatible":
        return _assay_unit_incompatible_message(detail)
    if code == "assay_duplicate_result" and detail.get("previous_row") is not None:
        return (
            f"Rows {detail.get('previous_row')} and {detail.get('row')} repeat "
            f"{detail.get('analyte')} for sample {detail.get('sample_code')}. "
            "Only one result per sample/analyte is supported, including different methods."
        )
    if code == "assay_sample_metadata_conflict" and detail.get("row") is not None:
        sources = detail.get("existing_source_ids") or ["manual metadata"]
        return (
            f"Row {detail.get('row')}: sample {detail.get('sample_code')} conflicts on "
            f"{detail.get('field')} between source {detail.get('data_source_id')} "
            f"and {', '.join(str(source) for source in sources)}. "
            "Reconcile the sample metadata before retrying."
        )
    return SAFE_FAILURE_MESSAGES.get(code or "", GENERIC_FAILURE_MESSAGE)
