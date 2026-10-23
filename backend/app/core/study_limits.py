"""Planning, screening, context and export bounds that capabilities publish and services enforce."""

PLANNING_LIMITS = {
    "home_runs": 500,
    "planned_units": 500,
    "factors": 20,
    "reference_runs": 12,
    "command_bytes": 4 * 1024 * 1024,
    "read_page": 200,
}
SCREENING_LIMITS = {
    "file_bytes": 16 * 1024 * 1024,
    "rows": 500,
    "mapped_metrics": 12,
    "reported_problems": 100,
    "preview_ttl_hours": 24,
    "culture_positions": 500,
}

CONTEXT_BYTES = 8 * 1024 * 1024
MANIFEST_BYTES = 16 * 1024 * 1024
PREPARED_BYTES = 5 * 1024**2
RESPONSE_DEFINITIONS = 12

CULTURE_REQUIRED_COLUMNS = ("plate_key", "well", "sample_code")
CULTURE_TIME_COLUMNS = ("sample_time_hours", "sample_ts_utc", "run_origin_ts_utc")
CULTURE_RESERVED_COLUMNS = (*CULTURE_REQUIRED_COLUMNS, "run_name", *CULTURE_TIME_COLUMNS)
ASSAY_REQUIRED_COLUMNS = ("sample_id", "assay_plate_key", "well", "technical_replicate_id")
ASSAY_TIME_COLUMNS = ("acquisition_ts_utc",)
# `acquisition_label` is reserved, not read: a mapping may not claim it as a metric, and
# like every unmapped column its text survives in the row's original cells.
ASSAY_RESERVED_COLUMNS = (*ASSAY_REQUIRED_COLUMNS, "acquisition_label", *ASSAY_TIME_COLUMNS)
