"""How many times each job family may run, how long it holds a claim, and when it retries.

`FAMILY_POLICIES` holds one row per worker family: its attempt ceiling, lease,
heartbeat, deadlines and backoff. `FAILURE_POLICIES` turns one stable ingestion
failure code into a decision: whether the worker retries it on its own, whether an
operator may retry it through the API, and how long an automatic retry waits.
Nothing classifies a failure by exception class (#661).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from types import MappingProxyType
from typing import Mapping

from app.core.env import env_float

MAX_BACKOFF_SECONDS = 300
DEFAULT_MAX_ATTEMPTS = 5

# The code an attempt carries when nothing named its failure.
UNCLASSIFIED_FAILURE_CODE = "ingestion_worker_failed"

# The reaper's own cause: no attempt reported it, so no step names it.
LEASE_EXPIRED_CODE = "attempt_lease_expired"


@dataclass(frozen=True)
class FamilyPolicy:
    """The attempt, lease, deadline and backoff numbers of one job family.

    Attributes:
        max_attempts: Attempts before the job fails as exhausted.
        lease_seconds: How long a claim stays valid without a renewal, or None when
            the family holds no lease.
        heartbeat_seconds: How often the owner renews its lease, or None when the
            family has no lease or derives the interval from it.
        sql_deadline_seconds: Statement deadline of the attempt's science, from the
            claim, or None when the family sets none.
        wall_deadline_seconds: Deadline of the whole attempt, from the claim and
            never renewed, or None when the family sets none.
        backoff_base_seconds: Delay after the first failed attempt.
        backoff_factor: What each later failed attempt multiplies the delay by.
        backoff_cap_seconds: The longest delay.
    """

    max_attempts: int
    lease_seconds: int | None = None
    heartbeat_seconds: float | None = None
    sql_deadline_seconds: int | None = None
    wall_deadline_seconds: int | None = None
    backoff_base_seconds: int = 0
    backoff_factor: int = 1
    backoff_cap_seconds: int = 0


@dataclass(frozen=True, kw_only=True)
class PreviewPolicy(FamilyPolicy):
    """Attempt policy with a required wall deadline for preview admission."""

    wall_deadline_seconds: int = field()


def capped_backoff(attempt: int, *, base: int, factor: int, cap: int) -> int:
    """Return the delay before the attempt after ``attempt``."""
    return min(base * factor ** max(attempt - 1, 0), cap)


# The lease is renewed every third of its length, so ingestion has no heartbeat of
# its own. A preview's heartbeat is short because it is also how its cancellation is seen.
PREVIEW_POLICY = PreviewPolicy(
    max_attempts=1, lease_seconds=5, heartbeat_seconds=0.5, wall_deadline_seconds=10
)
FAMILY_POLICIES: Mapping[str, FamilyPolicy] = MappingProxyType(
    {
        "ingestion": FamilyPolicy(
            max_attempts=DEFAULT_MAX_ATTEMPTS,
            lease_seconds=60,
            backoff_base_seconds=1,
            backoff_factor=2,
            backoff_cap_seconds=MAX_BACKOFF_SECONDS,
        ),
        "response": FamilyPolicy(
            max_attempts=3,
            lease_seconds=120,
            heartbeat_seconds=20,
            sql_deadline_seconds=300,
            wall_deadline_seconds=600,
        ),
        "artifact": FamilyPolicy(
            max_attempts=3,
            lease_seconds=120,
            heartbeat_seconds=20,
            sql_deadline_seconds=300,
            wall_deadline_seconds=600,
        ),
        "preview": PREVIEW_POLICY,
    }
)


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
        ingestion = FAMILY_POLICIES["ingestion"]
        return capped_backoff(
            attempt,
            base=ingestion.backoff_base_seconds,
            factor=ingestion.backoff_factor,
            cap=self.max_backoff_seconds,
        )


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

FAILURE_POLICIES: Mapping[str, RetryPolicy] = MappingProxyType(
    {
        # A file the worker cannot read now may be readable later; a file that is not
        # there, or is not the uploaded file, needs an operator to restore it.
        "source_read_failed": TRANSIENT,
        "source_file_missing": NEEDS_OPERATOR_ACTION,
        "source_checksum_mismatch": NEEDS_OPERATOR_ACTION,
        "attempt_lease_expired": TRANSIENT,
        "scientific_catalogue_changed": TRANSIENT,
        "run_origin_changed": TRANSIENT,
        # Seeding a metric, analyte or unit lets the same file ingest, so the
        # generation is worth resuming.
        "no_columns_matched_metric_catalog": NEEDS_OPERATOR_ACTION,
        "unknown_analyte": NEEDS_OPERATOR_ACTION,
        "unknown_unit": NEEDS_OPERATOR_ACTION,
        # A deployment carrying the stored parser profile lets the same job succeed.
        "source_interpretation_unsupported": NEEDS_OPERATOR_ACTION,
        "source_profile_rules_stale": NEEDS_OPERATOR_ACTION,
        # Declaring the run's correct origin lets the same assay file ingest.
        "time_inconsistent": NEEDS_OPERATOR_ACTION,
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
        "channel_rule_setpoint_mismatch": MALFORMED_INPUT,
        "assay_duplicate_result": MALFORMED_INPUT,
        "assay_sample_metadata_conflict": NEEDS_OPERATOR_ACTION,
        "assay_csv_invalid": MALFORMED_INPUT,
        "assay_csv_encoding_invalid": MALFORMED_INPUT,
        "assay_header_duplicate": MALFORMED_INPUT,
        "assay_header_empty": MALFORMED_INPUT,
        "assay_unit_incompatible": MALFORMED_INPUT,
        "clock_restart": MALFORMED_INPUT,
        "csv_column_before_time": MALFORMED_INPUT,
        "csv_parse_invalid": MALFORMED_INPUT,
        "csv_time_column_missing": MALFORMED_INPUT,
        "duplicate_timestamp": MALFORMED_INPUT,
        "no_rows_parsed": MALFORMED_INPUT,
        "non_finite_value": MALFORMED_INPUT,
        "time_missing": MALFORMED_INPUT,
        "time_not_numeric": MALFORMED_INPUT,
        "value_not_numeric": MALFORMED_INPUT,
        "timestamp_ambiguous_local_time": MALFORMED_INPUT,
        "timestamp_format_invalid": MALFORMED_INPUT,
        "timestamp_locale_ambiguous": MALFORMED_INPUT,
        "timestamp_nonexistent_local_time": MALFORMED_INPUT,
        "timestamp_timezone_required": MALFORMED_INPUT,
        "layout_block_absent": MALFORMED_INPUT,
        "layout_block_repeated": MALFORMED_INPUT,
        "layout_block_undeclared": MALFORMED_INPUT,
        "layout_bound_exceeded": MALFORMED_INPUT,
        "layout_cell_error": MALFORMED_INPUT,
        "layout_cell_outside_table": MALFORMED_INPUT,
        "layout_cell_type_mismatch": MALFORMED_INPUT,
        "layout_container_mismatch": MALFORMED_INPUT,
        "layout_display_scaled": MALFORMED_INPUT,
        "layout_elapsed_hms_invalid": MALFORMED_INPUT,
        "layout_formula_uncached": MALFORMED_INPUT,
        "layout_header_cell_unnamed": MALFORMED_INPUT,
        "layout_header_not_found": MALFORMED_INPUT,
        "layout_header_repeated": MALFORMED_INPUT,
        "layout_identifier_changed": MALFORMED_INPUT,
        "layout_merged_data_cell": MALFORMED_INPUT,
        "layout_sample_code_missing": MALFORMED_INPUT,
        "layout_series_key_missing": MALFORMED_INPUT,
        "layout_several_series": MALFORMED_INPUT,
        "layout_sheet_not_found": MALFORMED_INPUT,
        "layout_sheet_transposed": MALFORMED_INPUT,
        "layout_tag_missing": MALFORMED_INPUT,
        "layout_unit_changed": MALFORMED_INPUT,
        "layout_unit_conflict": MALFORMED_INPUT,
        "layout_unit_missing": MALFORMED_INPUT,
        "layout_unread_text_absent": MALFORMED_INPUT,
        "layout_workbook_format_unsupported": MALFORMED_INPUT,
        "layout_workbook_invalid": MALFORMED_INPUT,
        "layout_workbook_profile_required": MALFORMED_INPUT,
        "bio_ht_analyte_unmapped": MALFORMED_INPUT,
        "bio_ht_code_unknown": MALFORMED_INPUT,
        "bio_ht_dilution_invalid": MALFORMED_INPUT,
        "bio_ht_field_count": MALFORMED_INPUT,
        "bio_ht_title_invalid": MALFORMED_INPUT,
        "bio_ht_unit_missing": MALFORMED_INPUT,
        "bio_ht_version_unsupported": MALFORMED_INPUT,
        "report_format_unknown": MALFORMED_INPUT,
        "report_key_missing": MALFORMED_INPUT,
        "report_key_repeated": MALFORMED_INPUT,
        "report_key_unknown": MALFORMED_INPUT,
        "report_line_invalid": MALFORMED_INPUT,
        "report_result_unmapped": MALFORMED_INPUT,
        "report_unit_missing": MALFORMED_INPUT,
        "report_value_unexpected": MALFORMED_INPUT,
        # A failed remap must never apply later, even if its cause was transient.
        "remap_metric_reprocess_failed": MALFORMED_INPUT,
        # Every attempt reads the same immutable payload, so a refusal refuses again.
        "curation_failed": MALFORMED_INPUT,
        "invalid_worker_payload": MALFORMED_INPUT,
        "upload_destination_unavailable": MALFORMED_INPUT,
        UNCLASSIFIED_FAILURE_CODE: DEFAULT_POLICY,
    }
)


def policy_for(code: str | None) -> RetryPolicy:
    """Return the declared policy for one stable failure code."""
    return FAILURE_POLICIES.get(code or "", DEFAULT_POLICY)


TERMINATE_GRACE_SECONDS = 5.0
TERMINATE_WAIT_SECONDS = 1.0


def reaper_interval() -> float:
    """Read the seconds between reaper passes from the environment."""
    return env_float("JOB_REAPER_INTERVAL_SECONDS", default=5.0, minimum=0, blank="default")


def reaper_pass() -> timedelta:
    """Return the longest one reaper pass takes to reach and end one job."""
    return timedelta(seconds=reaper_interval() + TERMINATE_GRACE_SECONDS + TERMINATE_WAIT_SECONDS)


def ingestion_attempt_ceiling(code: str | None = None) -> int:
    """Return the attempts an ingestion job gets, lowered by the policy of failure ``code``.

    A policy cannot raise the family's ceiling, because the claim stops there.
    """
    family = FAMILY_POLICIES["ingestion"].max_attempts
    return family if code is None else min(family, policy_for(code).max_attempts)
