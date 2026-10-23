"""Retry policy for one ingestion attempt, declared per stable failure code.

The pipeline already names why an attempt failed. This registry is the single
place that turns one of those names into a decision: whether the worker retries
it on its own, whether an operator may retry it through the API, and how long an
automatic retry waits. Nothing classifies a failure by exception class (#661).
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

MAX_BACKOFF_SECONDS = 300
DEFAULT_MAX_ATTEMPTS = 5

# The code an attempt carries when nothing named its failure.
UNCLASSIFIED_FAILURE_CODE = "ingestion_worker_failed"

# The reaper's own cause: no attempt reported it, so no step names it.
LEASE_EXPIRED_CODE = "attempt_lease_expired"


@dataclass(frozen=True)
class RetryPolicy:
    """What one stable failure code allows the worker and an operator to do.

    Attributes:
        automatic_retry: Whether the worker returns the job to the queue itself.
        operator_retry: Whether `POST /ingestions/{job_id}/retry` may resume the
            same generation, which is only useful when something outside the file
            can change: a catalog row, a restored file, a deployed parser.
        max_attempts: Ceiling on automatic attempts before the job dead-letters
            as `exhausted`. A job's own `max_attempts` can only lower it.
        max_backoff_seconds: Cap on the exponential delay between attempts.
    """

    automatic_retry: bool
    operator_retry: bool
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    max_backoff_seconds: int = MAX_BACKOFF_SECONDS

    def __post_init__(self) -> None:
        """Reject bounds that would dead-letter on the first failure or never wait.

        Raises:
            ValueError: When either bound is below one.
        """
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.max_backoff_seconds < 1:
            raise ValueError("max_backoff_seconds must be at least 1")

    def backoff_seconds(self, attempt: int) -> int:
        """Return the delay before the attempt after ``attempt``."""
        return min(2 ** max(attempt - 1, 0), self.max_backoff_seconds)


# Infrastructure, or a bug: the same file may work on the next attempt.
TRANSIENT = RetryPolicy(automatic_retry=True, operator_retry=True)

# The file itself is wrong. Retrying reads the same bytes and fails the same way,
# and no operator action short of a new upload changes that.
MALFORMED_INPUT = RetryPolicy(automatic_retry=False, operator_retry=False)

# The file is fine; the catalog, the stored file, or the deployed parser is not.
# Automatic retry would burn the attempt ceiling before a human can act, so the
# operator retry is the one that resumes the same generation.
NEEDS_OPERATOR_ACTION = RetryPolicy(automatic_retry=False, operator_retry=True)

# An unclassified failure is a bug, and a bug is as likely to be a restart or a
# connection fault as a deterministic defect; the ceiling bounds the rest (#661).
DEFAULT_POLICY = TRANSIENT

FAILURE_POLICIES: Mapping[str, RetryPolicy] = MappingProxyType({
    # A file the worker cannot read now may be readable later; a file that is not
    # there needs an operator to restore it.
    "assay_source_read_failed": TRANSIENT,
    "source_file_missing": NEEDS_OPERATOR_ACTION,
    "attempt_lease_expired": TRANSIENT,
    "scientific_catalogue_changed": TRANSIENT,
    # Seeding a metric, analyte or unit lets the same file ingest, so the
    # generation is worth resuming.
    "no_columns_matched_metric_catalog": NEEDS_OPERATOR_ACTION,
    "unknown_analyte": NEEDS_OPERATOR_ACTION,
    "unknown_unit": NEEDS_OPERATOR_ACTION,
    # A deployment carrying the stored parser profile lets the same job succeed.
    "source_interpretation_unsupported": NEEDS_OPERATOR_ACTION,
    "ambr_catalog_format_unsupported": MALFORMED_INPUT,
    "ambr_catalog_invalid": MALFORMED_INPUT,
    "ambr_channel_duplicate": MALFORMED_INPUT,
    "ambr_experiment_format_unsupported": MALFORMED_INPUT,
    "ambr_history_format_unsupported": MALFORMED_INPUT,
    "ambr_history_invalid": MALFORMED_INPUT,
    "ambr_interval_invalid": MALFORMED_INPUT,
    "ambr_member_manifest_mismatch": MALFORMED_INPUT,
    "ambr_no_channels": MALFORMED_INPUT,
    "ambr_options_invalid": MALFORMED_INPUT,
    "ambr_record_invalid": MALFORMED_INPUT,
    "ambr_required_member_duplicate": MALFORMED_INPUT,
    "ambr_required_member_missing": MALFORMED_INPUT,
    "ambr_station_mismatch": MALFORMED_INPUT,
    "ambr_submicrosecond_collision": MALFORMED_INPUT,
    "ambr_timezone_invalid": MALFORMED_INPUT,
    "ambr_timezone_required": MALFORMED_INPUT,
    "ambr_too_many_records": MALFORMED_INPUT,
    "ambr_value_invalid": MALFORMED_INPUT,
    "ambr_zip_invalid": MALFORMED_INPUT,
    "ambr_zip_member_duplicate": MALFORMED_INPUT,
    "ambr_zip_member_encrypted": MALFORMED_INPUT,
    "ambr_zip_member_path_invalid": MALFORMED_INPUT,
    "ambr_zip_member_symlink": MALFORMED_INPUT,
    "ambr_zip_too_large": MALFORMED_INPUT,
    "ambr_zip_too_many_members": MALFORMED_INPUT,
    "channel_token_collision": MALFORMED_INPUT,
    "assay_duplicate_result": MALFORMED_INPUT,
    "assay_sample_metadata_conflict": NEEDS_OPERATOR_ACTION,
    "assay_csv_invalid": MALFORMED_INPUT,
    "assay_csv_encoding_invalid": MALFORMED_INPUT,
    "assay_header_duplicate": MALFORMED_INPUT,
    "assay_header_empty": MALFORMED_INPUT,
    "assay_source_checksum_mismatch": MALFORMED_INPUT,
    "assay_unit_incompatible": MALFORMED_INPUT,
    "csv_parse_invalid": MALFORMED_INPUT,
    "duplicate_timestamp": MALFORMED_INPUT,
    "no_rows_parsed": MALFORMED_INPUT,
    "non_finite_value": MALFORMED_INPUT,
    "timestamp_ambiguous_local_time": MALFORMED_INPUT,
    "timestamp_format_invalid": MALFORMED_INPUT,
    "timestamp_locale_ambiguous": MALFORMED_INPUT,
    "timestamp_nonexistent_local_time": MALFORMED_INPUT,
    "timestamp_timezone_required": MALFORMED_INPUT,
    # A synchronous failure must never apply later, even if its cause was transient.
    "remap_metric_reprocess_failed": MALFORMED_INPUT,
    # Every attempt reads the same immutable payload, so a refusal refuses again.
    "curation_failed": MALFORMED_INPUT,
    "invalid_worker_payload": MALFORMED_INPUT,
    "upload_destination_unavailable": MALFORMED_INPUT,
    UNCLASSIFIED_FAILURE_CODE: DEFAULT_POLICY,
})


def policy_for(code: str | None) -> RetryPolicy:
    """Return the declared policy for one stable failure code."""
    return FAILURE_POLICIES.get(code or "", DEFAULT_POLICY)
