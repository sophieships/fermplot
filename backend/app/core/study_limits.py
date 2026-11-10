"""Planning, context and export bounds that capabilities publish and services enforce."""

PLANNING_LIMITS = {
    "home_runs": 500,
    "planned_units": 500,
    "factors": 20,
    "reference_runs": 12,
    "command_bytes": 4 * 1024 * 1024,
    "read_page": 200,
}

CONTEXT_BYTES = 8 * 1024 * 1024
MANIFEST_BYTES = 16 * 1024 * 1024
PREPARED_BYTES = 5 * 1024**2
RESPONSE_DEFINITIONS = 12
