"""Safe user-facing causes for the stable ingestion failure codes.

Everything a client is shown about a failed ingestion is built here. Exception
text is not: it carries server paths, SQL statements and bound parameters, and it
reaches clients through both `GET /ingestions/{job_id}` and the `upload_metadata`
that `GET /data/{file_id}` returns whole.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

GENERIC_FAILURE_MESSAGE = (
    "Ingestion could not be completed. Retry later or contact an administrator."
)

SAFE_FAILURE_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        "ambr_timezone_required": (
            "The ambr250 station upload has no declared time zone."
        ),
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
        "csv_parse_invalid": "The file could not be read as CSV.",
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
        "timestamp_timezone_required": (
            "The file has a timestamp with no time zone, and none was supplied."
        ),
        "unknown_analyte": "A row names an analyte that is not in the metric catalog.",
        "unknown_unit": "A row names a unit symbol the unit catalog does not define.",
    }
)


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


def safe_failure_message(code: str | None, detail: Mapping[str, object]) -> str:
    """Return the public cause for one stable failure code and its safe context."""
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
