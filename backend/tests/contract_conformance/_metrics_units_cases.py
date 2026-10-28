"""Precise response conditions for pinned metric and unit catalogue defects."""

from tests.contract_conformance._harness import operation_key

def missing_catalogue(case, response, missing_ids):
    if response.status_code != 404:
        return False
    detail = response.json().get("detail")
    if case.operation.path == "/api/metric-types/selected":
        return ((case.query or {}).get("ids") == [missing_ids["metric_id"]]
                and detail == {"code": "metric_not_found"})
    if case.operation.path.startswith("/api/units/"):
        return (case.path_parameters.get("unit_id") == missing_ids["unit_id"]
                and detail == {"code": "unit_not_found"})
    if "metric_id" in (case.path_parameters or {}):
        return case.path_parameters["metric_id"] == missing_ids["metric_id"] and detail == f"Metric type with id '{case.path_parameters['metric_id']}' not found"
    if "code" in (case.path_parameters or {}):
        return case.path_parameters["code"] == missing_ids["code"] and detail == f"Metric with code '{case.path_parameters['code']}' not found"
    return False


def _pagination_overflow(case, response):
    if response.status_code != 500 or response.text != "Internal Server Error":
        return False
    query = case.query or {}
    if operation_key(case.operation) == "GET /api/metrics":
        return int(query.get("offset", 0)) > 9223372036854775807
    if operation_key(case.operation) == "GET /api/metrics/{code}/history":
        return (int(query.get("page", 1)) - 1) * int(query.get("page_size", 20)) > 9223372036854775807
    return False


def _empty_slug(case, response):
    return (operation_key(case.operation) == "POST /api/metrics" and response.status_code == 400
            and response.json() == {"detail": "Cannot generate metric code: display_name produced an empty slug"})


def _malformed_json(case, response):
    return (operation_key(case.operation) in {"POST /api/metrics/resolve", "PUT /api/metric-types/{metric_id}/quality-rules",
                                            "PUT /api/units/{unit_id}"}
            and response.status_code == 400
            and isinstance(case.body, bytes)
            and response.json() == {"detail": "There was an error parsing the body"})


def _nullable_names(case, response):
    return (operation_key(case.operation) == "PUT /api/metrics/{code}" and response.status_code == 500
            and isinstance(case.body, dict) and "alternative_names" in case.body
            and case.body["alternative_names"] is None
            and response.headers.get("content-type", "").startswith("application/json")
            and response.json() == {"detail": f"Failed to load metric '{case.path_parameters['code']}'. Please contact support."})


KNOWN = (("undeclared-status", missing_catalogue),
         ("server-error", _pagination_overflow), ("undeclared-status", _pagination_overflow),
         ("undeclared-status", _empty_slug), ("undeclared-status", _malformed_json),
         ("server-error", _nullable_names), ("undeclared-status", _nullable_names))
