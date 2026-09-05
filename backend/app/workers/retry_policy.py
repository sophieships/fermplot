"""Retry policy for one ingestion attempt, declared per stable failure code.

The pipeline already names why an attempt failed. This registry is the single
place that turns one of those names into a decision: whether the worker retries
it on its own, whether an operator may retry it through the API, and how long an
automatic retry waits. Nothing classifies a failure by exception class (#661).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.audit_snapshots import UNCLASSIFIED_FAILURE_CODE

MAX_BACKOFF_SECONDS = 300
DEFAULT_MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class RetryPolicy:
    """What one stable failure code allows the worker and an operator to do.

    Attributes:
        automatic_retry: Whether the worker returns the job to the queue itself.
        operator_retry: Whether `POST /ingestions/{job_id}/retry` may resume the
            same generation, which is only useful when something outside the file
            can change: a catalog row, a restored file, a deployed parser.
        max_attempts: Ceiling on automatic attempts before the job dead-letters
            as `exhausted`.
        max_backoff_seconds: Cap on the exponential delay between attempts.
    """

    automatic_retry: bool
    operator_retry: bool
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    max_backoff_seconds: int = MAX_BACKOFF_SECONDS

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

# An unclassified exception is a bug rather than an input defect, and a bug is as
# likely to be a deploy-time or connection fault as a deterministic one. Retrying
# it on the standard backoff recovers the transient ones and bounds the rest: five
# attempts, then `dead_letter` with `failure_kind = 'exhausted'`, which an operator
# can still retry once the bug is fixed. Refusing to retry would instead strand
# every job that a restart or a network blip touched.
DEFAULT_POLICY = TRANSIENT

FAILURE_POLICIES: dict[str, RetryPolicy] = {
    # Storage: a file the worker cannot read now may be readable later, while a
    # file that is not there is not coming back without an operator restoring it.
    "assay_source_read_failed": TRANSIENT,
    "source_file_missing": NEEDS_OPERATOR_ACTION,
    # Catalog identity: seeding a metric, analyte, or unit makes the same bytes
    # ingest, so the generation is worth resuming.
    "no_columns_matched_metric_catalog": NEEDS_OPERATOR_ACTION,
    "unknown_analyte": NEEDS_OPERATOR_ACTION,
    "unknown_unit": NEEDS_OPERATOR_ACTION,
    # Runtime identity: the stored parser profile is one this deployment cannot
    # reproduce, so a deployment that carries it makes the same job succeed.
    "source_interpretation_unsupported": NEEDS_OPERATOR_ACTION,
    # Malformed or unusable input.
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
    # Refusals the queue can never satisfy: the payload names work this worker
    # cannot run, so the same job will refuse again on every attempt.
    "assay_reprocess_unsupported": MALFORMED_INPUT,
    "curation_failed": MALFORMED_INPUT,
    "invalid_worker_payload": MALFORMED_INPUT,
    UNCLASSIFIED_FAILURE_CODE: DEFAULT_POLICY,
}


def policy_for(code: str | None) -> RetryPolicy:
    """Return the declared policy for one stable failure code."""
    return FAILURE_POLICIES.get(code or "", DEFAULT_POLICY)
