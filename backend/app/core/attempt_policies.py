"""Job family attempt policies; failures classify by stable code, never exception class (#661)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from types import MappingProxyType
from typing import Mapping

from app.core.env import env_float

# Fallback when neither the step nor the attempt error supplies a failure code.
UNCLASSIFIED_FAILURE_CODE = "ingestion_worker_failed"
# Public ingestion code for a claim ended by queue lease expiry.
LEASE_EXPIRED_CODE = "attempt_lease_expired"


@dataclass(frozen=True)
class FamilyPolicy:
    """Set claim, deadline, and retry limits for one job family.

    Attributes:
        max_attempts: Attempt ceiling, including the first claim.
        lease_seconds: Claim lifetime without renewal, or None for a family without a lease.
        heartbeat_seconds: Renewal interval, or None to use one third of the lease when present.
        sql_deadline_seconds: SQL deadline measured from claim, or None to omit it.
        wall_deadline_seconds: Whole-attempt deadline from claim, or None. Renewal never extends it.
        backoff_base_seconds: Delay after the first failure, subject to the cap.
        backoff_factor: Multiplier for each subsequent failure.
        backoff_cap_seconds: Maximum retry delay.
        retry_wall_deadline: Whether a wall timeout may retry while attempts remain.
    """

    max_attempts: int
    lease_seconds: int | None = None
    heartbeat_seconds: float | None = None
    sql_deadline_seconds: int | None = None
    wall_deadline_seconds: int | None = None
    backoff_base_seconds: int = 0
    backoff_factor: int = 1
    backoff_cap_seconds: int = 0
    retry_wall_deadline: bool = False


@dataclass(frozen=True, kw_only=True)
class PreviewPolicy(FamilyPolicy):
    wall_deadline_seconds: int = field()


def capped_backoff(attempt: int, *, base: int, factor: int, cap: int) -> int:
    return min(base * factor ** max(attempt - 1, 0), cap)


# Preview heartbeat stays at 0.5s because cancellation is observed on heartbeat;
# omitting heartbeat_seconds renews every third of lease_seconds.
PREVIEW_POLICY = PreviewPolicy(
    max_attempts=1, lease_seconds=5, heartbeat_seconds=0.5, wall_deadline_seconds=10
)
FAMILY_POLICIES: Mapping[str, FamilyPolicy] = MappingProxyType(
    {
        "ingestion": FamilyPolicy(
            max_attempts=5,
            lease_seconds=60,
            backoff_base_seconds=1,
            backoff_factor=2,
            backoff_cap_seconds=300,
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
        "source_preview": FamilyPolicy(
            max_attempts=1, lease_seconds=30, heartbeat_seconds=0.5, wall_deadline_seconds=600
        ),
        "source_profile_tables": FamilyPolicy(
            max_attempts=3,
            lease_seconds=60,
            wall_deadline_seconds=600,
            backoff_base_seconds=1,
            backoff_factor=2,
            backoff_cap_seconds=2,
            retry_wall_deadline=True,
        ),
    }
)


@dataclass(frozen=True)
class RetryPolicy:
    """Control worker and operator retries for a failure code.

    Allow the worker to requeue while attempts remain, or let an operator resume the same
    ingestion generation through POST /ingestions/{job_id}/retry.
    """

    automatic_retry: bool
    operator_retry: bool


TRANSIENT = RetryPolicy(automatic_retry=True, operator_retry=True)
MALFORMED_INPUT = RetryPolicy(automatic_retry=False, operator_retry=False)

# Automatic retry would exhaust max_attempts before an operator can fix external state.
NEEDS_OPERATOR_ACTION = RetryPolicy(automatic_retry=False, operator_retry=True)

# Default to TRANSIENT because unclassified failures include restarts and connection
# faults; max_attempts bounds deterministic defects (#661).
DEFAULT_POLICY = TRANSIENT

FAILURE_POLICIES: Mapping[str, RetryPolicy] = MappingProxyType(
    {
        "source_read_failed": TRANSIENT,
        "source_file_missing": NEEDS_OPERATOR_ACTION,
        "source_checksum_mismatch": NEEDS_OPERATOR_ACTION,
        "source_layout_changed": MALFORMED_INPUT,
        "attempt_lease_expired": TRANSIENT,
        "scientific_catalogue_changed": TRANSIENT,
        "run_origin_changed": TRANSIENT,
        "run_origin_hours_disagree": NEEDS_OPERATOR_ACTION,
        "no_columns_matched_metric_catalog": NEEDS_OPERATOR_ACTION,
        "unknown_analyte": NEEDS_OPERATOR_ACTION,
        "unknown_unit": NEEDS_OPERATOR_ACTION,
        "authority_revoked": NEEDS_OPERATOR_ACTION,
        "source_interpretation_unsupported": NEEDS_OPERATOR_ACTION,
        "source_profile_rules_stale": NEEDS_OPERATOR_ACTION,
        # Operator can fix the declared run origin so the same assay file ingests.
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
        "assay_corrected_result_conflict": NEEDS_OPERATOR_ACTION,
        "assay_csv_invalid": MALFORMED_INPUT,
        "sample_storage_invalid": MALFORMED_INPUT,
        "sample_volume_invalid": MALFORMED_INPUT,
        "unknown_withdrawal_kind": MALFORMED_INPUT,
        "assay_csv_encoding_invalid": MALFORMED_INPUT,
        "assay_header_duplicate": MALFORMED_INPUT,
        "assay_header_empty": MALFORMED_INPUT,
        "assay_unit_incompatible": MALFORMED_INPUT,
        "clock_review_required": MALFORMED_INPUT,
        "clock_reset_repeated": MALFORMED_INPUT,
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
        "timestamp_calendar_invalid": MALFORMED_INPUT,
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
        "layout_profile_invalid": MALFORMED_INPUT,
        "layout_display_scaled": MALFORMED_INPUT,
        "number_group_ambiguous": MALFORMED_INPUT,
        "not_detected": MALFORMED_INPUT,
        "sample_results_conflict": MALFORMED_INPUT,
        "below_detection": MALFORMED_INPUT,
        "above_detection": MALFORMED_INPUT,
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
        "curation_remap_superseded": MALFORMED_INPUT,
        # Retries read the same immutable payload, so these refusals never self-resolve.
        "curation_failed": MALFORMED_INPUT,
        "invalid_worker_payload": MALFORMED_INPUT,
        "upload_destination_unavailable": MALFORMED_INPUT,
        UNCLASSIFIED_FAILURE_CODE: DEFAULT_POLICY,
    }
)


def policy_for(code: str | None) -> RetryPolicy:
    """Return the retry policy for ``code``, defaulting to ``DEFAULT_POLICY`` if unknown/None."""
    return FAILURE_POLICIES.get(code or "", DEFAULT_POLICY)


TERMINATE_GRACE_SECONDS = 5.0
TERMINATE_WAIT_SECONDS = 1.0


def reaper_interval() -> float:
    return env_float("JOB_REAPER_INTERVAL_SECONDS", default=5.0, minimum=0, blank="default")


def reaper_pass() -> timedelta:
    """Return the worst-case duration for one reaper pass to reach and terminate a job."""
    return timedelta(seconds=reaper_interval() + TERMINATE_GRACE_SECONDS + TERMINATE_WAIT_SECONDS)
