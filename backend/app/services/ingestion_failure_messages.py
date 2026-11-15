"""Safe user-facing causes for the stable ingestion failure codes.

Everything a client is shown about a failed ingestion is built here. Exception
text is not: it carries server paths, SQL statements and bound parameters, and it
reaches clients through both `GET /ingestions/{job_id}` and the warning a duplicate
upload of a failed file returns.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

GENERIC_FAILURE_MESSAGE = (
    "Ingestion could not be completed. Retry later or contact an administrator."
)

SAFE_FAILURE_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        "ambr_catalog_format_unsupported": (
            "The station's VariableIdentifiers.txt is not a Format Version 2.0 catalog."
        ),
        "ambr_catalog_invalid": "The station's VariableIdentifiers.txt could not be read.",
        "ambr_channel_duplicate": "The channel list names one channel twice.",
        "ambr_experiment_format_unsupported": (
            "The station's ambr250 Experiment.txt has an unsupported format."
        ),
        "ambr_history_format_unsupported": (
            "A history file in the station ZIP is not a PEGASUS_TIMESERIES_FILE_003 file."
        ),
        "ambr_history_invalid": "A history file in the station ZIP could not be read.",
        "ambr_interval_invalid": "The import interval is not a valid start and end time.",
        "ambr_member_manifest_mismatch": (
            "The station ZIP no longer matches the channels recorded for this upload."
        ),
        "ambr_no_channels": "The station upload selects no channels to import.",
        "ambr_options_invalid": "The ambr250 import options are not valid.",
        "ambr_record_invalid": "A history file in the station ZIP has an unreadable record.",
        "ambr_required_member_duplicate": (
            "The station ZIP holds more than one catalog or experiment file."
        ),
        "ambr_required_member_missing": (
            "The station ZIP has no VariableIdentifiers.txt or ambr250 Experiment.txt."
        ),
        "ambr_station_mismatch": (
            "The history files in the station ZIP belong to more than one station."
        ),
        "ambr_submicrosecond_collision": (
            "A channel has two different timestamps within one microsecond."
        ),
        "ambr_timezone_invalid": "The declared time zone is not a known time zone.",
        "ambr_timezone_required": (
            "The ambr250 station upload has no declared time zone."
        ),
        "ambr_too_many_records": "The station import has more records than the limit.",
        "ambr_value_invalid": (
            "A history file has a value that is not a number, NaN, Infinity or empty."
        ),
        "ambr_zip_invalid": "The station upload is not a readable ZIP file.",
        "ambr_zip_member_duplicate": "The station ZIP repeats a member path.",
        "ambr_zip_member_encrypted": "The station ZIP has an encrypted member.",
        "ambr_zip_member_path_invalid": "The station ZIP has a member with an unsafe path.",
        "ambr_zip_member_symlink": "The station ZIP has a member that is a symbolic link.",
        "ambr_zip_too_large": "The station ZIP expands beyond the size limit.",
        "ambr_zip_too_many_members": "The station ZIP has too many members.",
        "channel_token_collision": (
            "Two source channels share one channel token with different descriptions."
        ),
        "assay_csv_encoding_invalid": "The assay file is not valid UTF-8 text.",
        "assay_csv_invalid": "The assay file could not be processed.",
        "assay_header_duplicate": "The assay file repeats a column heading.",
        "assay_header_empty": "The assay file has a blank column heading.",
        "assay_source_checksum_mismatch": (
            "The retained source file no longer matches the uploaded file."
        ),
        "assay_duplicate_result": "The file repeats a result for one sample and analyte.",
        "assay_sample_metadata_conflict": "A sample conflicts with existing source metadata.",
        "assay_source_read_failed": "The retained source file could not be read.",
        "attempt_lease_expired": "The worker running this ingestion stopped.",
        "scientific_catalogue_changed": (
            "Metric or unit definitions changed during ingestion. The attempt can be retried."
        ),
        "clock_restart": "The file has a time that is earlier than the time above it.",
        "csv_column_before_time": (
            "The file has a column with readings before its first time column."
        ),
        "csv_parse_invalid": "The file could not be read as CSV.",
        "csv_time_column_missing": "The file has no 'Time (h)' or 'Timestamp' column.",
        "curation_failed": "A curation step could not be completed.",
        "duplicate_timestamp": (
            "The file reports one metric twice at the same instant."
        ),
        "upload_destination_unavailable": (
            "The planned destination or upload authority changed. "
            "Upload again with the current destination."
        ),
        "invalid_worker_payload": (
            "This ingestion was queued with a request the worker cannot run."
        ),
        "no_columns_matched_metric_catalog": (
            "No uploaded columns matched the metric catalog."
        ),
        "no_rows_parsed": "No measurement rows could be read from the file.",
        "non_finite_value": "The file contains a value that is not a finite number.",
        "remap_metric_reprocess_failed": (
            "Reprocessing after the metric change could not be completed."
        ),
        "source_file_missing": "The retained source file is unavailable.",
        "source_interpretation_unsupported": (
            "This deployment cannot reproduce the parser settings this upload was "
            "read with."
        ),
        "timestamp_ambiguous_local_time": (
            "The file has a local time that occurs twice on a clock change."
        ),
        "timestamp_format_invalid": (
            "The file has a timestamp that is not an ISO-8601 instant."
        ),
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
    row, column = detail.get("row"), detail.get("column")
    if row is None or column is None:
        return None
    where = f"Row {row}, column {_quoted(column)}"
    if code.startswith("timestamp_") and detail.get("rule") is not None:
        return f"{where}: timestamp {_quoted(detail.get('value'))} {detail['rule']}."
    if code == "non_finite_value":
        return f"{where}: {_quoted(detail.get('value'))} is not a finite number."
    if code == "value_not_numeric":
        return f"{where}: {_quoted(detail.get('value'))} is not a number."
    if code == "time_not_numeric":
        return f"{where}: {_quoted(detail.get('value'))} is not a number of hours."
    if code == "time_missing" and detail.get("value_column") is not None:
        return f"{where} has no time for the reading in column {_quoted(detail['value_column'])}."
    if code == "clock_restart" and detail.get("previous_row") is not None:
        return (
            f"{where}: time {_quoted(detail.get('value'))} is earlier than "
            f"{_quoted(detail.get('previous_value'))} in row {detail['previous_row']}."
        )
    return None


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
