"""Schema-invalid run request bodies the scoped commands refuse with a validation 422."""

PINS = [
    {
        "id": "runs-53",
        "method": "POST",
        "path": "/api/runs/{run_id}/events",
        "query": [],
        "body": {"event_type": "", "time_source": "000000000000000000000"},
        "missing": False,
    },
    {
        "id": "runs-66",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"end_ts_utc": 30, "change_reason": "correction"},
        "missing": False,
    },
    {
        "id": "runs-72",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"start_time_hours": False, "change_reason": "correction"},
        "missing": False,
    },
    {
        "id": "runs-73",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"start_ts_utc": 0.0, "change_reason": "correction"},
        "missing": False,
    },
    {
        "id": "runs-76",
        "method": "POST",
        "path": "/api/runs/{run_id}/events",
        "query": [],
        "body": {"event_type": "000000000000000000000000000000000000000000000000000"},
        "missing": False,
    },
    {
        "id": "runs-78",
        "method": "POST",
        "path": "/api/runs/{run_id}/phases",
        "query": [],
        "body": {"phase_type": "0", "start_time_hours": False},
        "missing": False,
    },
]
