"""Single-request run response contract defect cases."""

PINS = [
    {
        "id": "runs-01",
        "method": "GET",
        "path": "/api/runs/{run_id}",
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-02",
        "method": "GET",
        "path": "/api/runs",
        "query": [["started_after", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_run_filter",
                "message": "started_after must be an ISO 8601 date or datetime",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-03",
        "method": "GET",
        "path": "/api/runs",
        "query": [["started_before", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_run_filter",
                "message": "started_before must be an ISO 8601 date or datetime",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-04",
        "method": "GET",
        "path": "/api/runs",
        "query": [["tag", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {"code": "invalid_run_filter", "message": "tag values cannot be empty"}
        },
        "missing": False,
    },
    {
        "id": "runs-05",
        "method": "GET",
        "path": "/api/runs",
        "query": [
            ["experiment_id", "1c6a5c96-4a55-117b-801f-0b0cdb08475b"],
            ["unassigned", "true"],
        ],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_run_filter",
                "message": "unassigned cannot be combined with experiment_id",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-06",
        "method": "GET",
        "path": "/api/runs/facets",
        "query": [["started_after", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_run_filter",
                "message": "started_after must be an ISO 8601 date or datetime",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-07",
        "method": "GET",
        "path": "/api/runs/facets",
        "query": [["started_before", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_run_filter",
                "message": "started_before must be an ISO 8601 date or datetime",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-08",
        "method": "GET",
        "path": "/api/runs/facets",
        "query": [["status", ""]],
        "body": None,
        "status": 422,
        "response": {"detail": "status values cannot be empty"},
        "missing": False,
        "issue": 1667,
        "failure_class": "body-schema",
    },
    {
        "id": "runs-09",
        "method": "GET",
        "path": "/api/runs/summary",
        "query": [["ids", "e3e70682-c209-1cac-a29f-6fbed82c07cd"], ["columns", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_run_summary_request",
                "message": "columns entries must look like metric:<code>:<aggregation>",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-12",
        "method": "PATCH",
        "path": "/api/runs/{run_id}",
        "query": [],
        "body": {"description": None},
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-13",
        "method": "GET",
        "path": "/api/runs/{run_id}/acquisitions",
        "query": [["ids", "e3e70682-c209-1cac-a29f-6fbed82c07cd"], ["offset", 2]],
        "body": None,
        "status": 422,
        "response": {"detail": {"code": "invalid_response_input_selection"}},
        "missing": False,
    },
    {
        "id": "runs-14",
        "method": "GET",
        "path": "/api/runs/{run_id}/acquisitions",
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-15",
        "method": "GET",
        "path": "/api/runs/{run_id}/data",
        "query": [
            ["series_representation", "acquisition-v1"],
            ["catalog", "0000000000000000000000000000000000000000000000000000000000000000"],
        ],
        "body": None,
        "status": 409,
        "response": {
            "detail": {
                "code": "run_data_revision_mismatch",
                "current_data_revision": "0",
                "current_catalog_fingerprint": "094fd6b56a8e0a5be7796cc956b4e375392211f425692ff7cfbd7fc26671ac9f",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-16",
        "method": "GET",
        "path": "/api/runs/{run_id}/data",
        "query": [["series_representation", "acquisition-v1"], ["rev", "x"]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_data_revision",
                "message": "rev must be a canonical nonnegative decimal revision",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-17",
        "method": "GET",
        "path": "/api/runs/{run_id}/data",
        "query": [["series_representation", "acquisition-v1"], ["quality", "z"]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_quality_filter",
                "message": "quality must be one of: good, suspect, bad (got 'z')",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-18",
        "method": "GET",
        "path": "/api/runs/{run_id}/data",
        "query": [["series_representation", "acquisition-v1"], ["quality", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_quality_filter",
                "message": "quality filter must include at least one of good, suspect, bad",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-19",
        "method": "GET",
        "path": "/api/runs/{run_id}/data",
        "query": [
            ["series_representation", "acquisition-v1"],
            ["start_hours", 1],
            ["end_hours", 0],
        ],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_hour_window",
                "message": "start_hours must be less than or equal to end_hours",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-20",
        "method": "GET",
        "path": "/api/runs/{run_id}/events",
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-21",
        "method": "POST",
        "path": "/api/runs/{run_id}/events",
        "query": [],
        "body": {"event_type": ""},
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-22",
        "method": "GET",
        "path": "/api/runs/{run_id}/export",
        "query": [["include", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_export_components",
                "message": "unknown export components: ''; choose from metadata, timeseries, assays, events, phases, sources, audit",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-23",
        "method": "GET",
        "path": "/api/runs/{run_id}/phases",
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-24",
        "method": "POST",
        "path": "/api/runs/{run_id}/phases",
        "query": [],
        "body": {"phase_type": "0", "start_event_id": "e3e70682-c209-1cac-a29f-6fbed82c07cd"},
        "status": 422,
        "response": {
            "detail": {"code": "invalid_process_phase", "message": "start_event_id not found"}
        },
        "missing": False,
    },
    {
        "id": "runs-25",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"start_time_hours": None},
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_process_phase",
                "message": "process phase requires start_event_id, start_ts_utc, or start_time_hours",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-26",
        "method": "GET",
        "path": "/api/runs",
        "query": [["status", ""]],
        "body": None,
        "status": 422,
        "response": {"detail": "status values cannot be empty"},
        "missing": False,
        "issue": 1667,
        "failure_class": "body-schema",
    },
    {
        "id": "runs-27",
        "method": "GET",
        "path": "/api/runs/facets",
        "query": [
            ["experiment_id", "e3e70682-c209-1cac-a29f-6fbed82c07cd"],
            ["unassigned", "true"],
        ],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_run_filter",
                "message": "unassigned cannot be combined with experiment_id",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-28",
        "method": "DELETE",
        "path": "/api/runs/{run_id}",
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-30",
        "method": "GET",
        "path": "/api/runs/{run_id}/acquisitions",
        "query": [["ids", "e3e70682-c209-1cac-a29f-6fbed82c07cd"]],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": False,
        "missing_acquisition": True,
    },
    {
        "id": "runs-31",
        "method": "GET",
        "path": "/api/runs/{run_id}/data",
        "query": [["series_representation", "acquisition-v1"], ["metrics", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_metric_filter",
                "message": "metrics entries must not be blank",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-33",
        "method": "GET",
        "path": "/api/runs/{run_id}/export",
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-34",
        "method": "POST",
        "path": "/api/runs/{run_id}/phases",
        "query": [],
        "body": {
            "phase_type": "production",
            "start_time_hours": 0,
            "end_event_id": "e3e70682-c209-1cac-a29f-6fbed82c07cd",
        },
        "status": 422,
        "response": {
            "detail": {"code": "invalid_process_phase", "message": "end_event_id not found"}
        },
        "missing": False,
    },
    {
        "id": "runs-35",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"end_event_id": "e3e70682-c209-1cac-a29f-6fbed82c07cd"},
        "status": 422,
        "response": {
            "detail": {"code": "invalid_process_phase", "message": "end_event_id not found"}
        },
        "missing": False,
    },
    {
        "id": "runs-36",
        "method": "GET",
        "path": "/api/runs/facets",
        "query": [["tag", ""]],
        "body": None,
        "status": 422,
        "response": {
            "detail": {"code": "invalid_run_filter", "message": "tag values cannot be empty"}
        },
        "missing": False,
    },
    {
        "id": "runs-37",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {
            "description": "",
            "end_event_id": "24ca4c91-5fa8-38a7-8e7f-ef06ed5e2838",
            "end_time_hours": None,
            "end_ts_utc": "9356-03-21T06:53:52Z",
            "phase_type": None,
            "start_event_id": "d1fba9f9-23de-1f50-81f1-8df9964acd36",
            "start_time_hours": None,
            "start_ts_utc": "2000-01-01T03:21:06Z",
        },
        "status": 422,
        "response": {"detail": "start_event_id not found"},
        "missing": False,
        "issue": 1674,
        "failure_class": "body-schema",
    },
    {
        "id": "runs-41",
        "method": "GET",
        "path": "/api/runs/{run_id}/acquisitions",
        "query": [["offset", 9223372036854775808]],
        "body": None,
        "status": 500,
        "response": "Internal Server Error",
        "missing": False,
        "issue": 1694,
        "failure_class": "server-error",
    },
    {
        "id": "runs-42",
        "method": "GET",
        "path": "/api/runs/{run_id}/data",
        "query": [["series_representation", "acquisition-v1"]],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-45",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"end_time_hours": -1},
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_process_phase",
                "message": "end_time_hours must be greater than or equal to start_time_hours",
            }
        },
        "missing": False,
    },
    {
        "id": "runs-50",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"phase_type": None},
        "status": 500,
        "response": "Internal Server Error",
        "missing": False,
        "issue": 1698,
        "failure_class": "server-error",
    },
    {
        "id": "runs-54",
        "method": "POST",
        "path": "/api/runs/{run_id}/phases",
        "query": [],
        "body": {"phase_type": "production", "start_time_hours": 0},
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-55",
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"end_ts_utc": "2000-01-01T00:00:00Z"},
        "status": 422,
        "response": {
            "detail": {
                "code": "invalid_process_phase",
                "message": "end_ts_utc must be greater than or equal to start_ts_utc",
            }
        },
        "missing": False,
        "phase_seed": {"start_ts_utc": "2001-01-01T00:00:00Z", "start_time_hours": None},
    },
    {
        "method": "PUT",
        "path": "/api/runs/{run_id}/phases/{phase_id}",
        "query": [],
        "body": {"description": None},
        "id": "runs-60",
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-79",
        "method": "GET",
        "path": "/api/runs/{run_id}/growth-suggestion",
        "query": [["quality", "bad"]],
        "body": None,
        "missing": False,
    },
    {
        "id": "runs-80",
        "method": "PATCH",
        "path": "/api/runs/{run_id}",
        "query": [],
        "body": {"status": "draft"},
        "status": 409,
        "response": {
            "detail": {"code": "run_status_move_refused", "from": "completed", "to": "draft"}
        },
        "missing": False,
    },
    {
        "id": "runs-81",
        "method": "GET",
        "path": "/api/runs/{run_id}/growth-suggestion",
        "query": [],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "not_found"}},
        "missing": True,
    },
    {
        "id": "runs-82",
        "method": "GET",
        "path": "/api/runs/{run_id}/growth-suggestion",
        "query": [["metric_id", "00000000-0000-4000-8000-000000000099"]],
        "body": None,
        "status": 404,
        "response": {"detail": {"code": "metric_not_found"}},
        "missing": False,
    },
]
