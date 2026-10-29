"""Golden-contract coverage for sample, assay and persisted analysis operations."""

from copy import deepcopy
from datetime import datetime
from uuid import uuid4

import pytest
from hypothesis import given
from jsonschema import Draft202012Validator, FormatChecker

from tests.contract_conformance._harness import (
    DOCUMENT,
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    settings,
)
from tests.test_analysis_lineage_reads import _seed_growth_run
from tests.test_sample_commands import _sample

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="samples") + operations(tag="analysis")


@pytest.fixture
def lane_world(series_study, authed_client, ids):
    """Seed only the resources needed by the requested operation."""
    def build(operation):
        client = authed_client(series_study)
        headers = authorized_headers(series_study.actor)
        if "analysis" in operation.definition.raw["tags"]:
            run_id, _biomass_id, _product_id = _seed_growth_run(
                series_study.engine.url.render_as_string(hide_password=False), dense_points=0,
            )
            analysis = client.post(
                "/api/analysis-runs", headers=headers, json={"run_id": str(run_id)},
            )
            assert analysis.status_code == 200, analysis.text
            identifiers = ids(series_study, run_id=run_id, analysis_run_id=analysis.json()["id"])
        else:
            sample_id = _sample(client, headers, str(series_study.run_ids[0]))
            identifiers = ids(series_study, sample_id=sample_id)
        return client, headers, identifiers
    return build


def _known_error(case, response):
    if response.status_code != 422:
        return False
    payload = response.json()
    if set(payload) != {"detail"} or not isinstance(payload["detail"], str):
        return False
    detail = payload["detail"]
    key = operation_key(case.operation)
    if key in {
        "GET /api/runs/{run_id}/samples", "GET /api/runs/{run_id}/assay-results",
    } and detail == "after_id requires cursor pagination":
        return bool((case.query or {}).get("after_id"))
    if key == "POST /api/samples/{sample_id}/assay-results":
        return (isinstance(case.body, dict)
                and detail == f"Unknown measurement type code: {case.body.get('measurement_type_code')}")
    if key in {
        "POST /api/analysis-runs", "GET /api/runs/{run_id}/assay-results",
        "GET /api/runs/{run_id}/derived-metrics",
        "POST /api/runs/{run_id}/derived-metrics/recompute",
    }:
        return (detail == "quality filter must include at least one of good, suspect, bad"
                or detail.startswith("quality must be one of: "))
    return False


def _naive_sample_dates(case, response):
    if response.status_code != 200 or operation_key(case.operation) not in {
        "GET /api/runs/{run_id}/samples", "GET /api/samples/{sample_id}",
    }:
        return False
    payload = deepcopy(response.json())
    rows = payload.get("samples", [payload])
    changed = False
    for row in rows:
        for field in ("created_at", "updated_at"):
            value = row[field]
            if datetime.fromisoformat(value).tzinfo is None:
                row[field] = value + "Z"
                changed = True
    definition = DOCUMENT["paths"][case.operation.path]["get"]["responses"]["200"]
    schema = {"components": DOCUMENT["components"], **definition["content"]["application/json"]["schema"]}
    return changed and Draft202012Validator(schema, format_checker=FormatChecker()).is_valid(payload)


def _not_found(case, response, identifiers):
    if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
        return False
    key = operation_key(case.operation)
    if key in {operation_key(op) for op in OPERATIONS if op.path_parameters}:
        return any(value == identifiers[name][1]
                   for name, value in (case.path_parameters or {}).items())
    return (key == "POST /api/analysis-runs" and isinstance(case.body, dict)
            and case.body.get("run_id") == identifiers["run_id"][1])


def _duplicate_sample(case, response):
    return (operation_key(case.operation) == "POST /api/runs/{run_id}/samples"
            and response.status_code == 409
            and response.json().get("detail", {}).get("code") == "sample_code_exists")


def _offset_overflow(case, response):
    return (operation_key(case.operation) in {
                "GET /api/samples/{sample_id}/assay-results",
                "GET /api/runs/{run_id}/samples", "GET /api/analysis-runs",
            } and response.status_code == 500 and response.text == "Internal Server Error"
            and int((case.query or {}).get("offset", 0)) > 9223372036854775807)


def _invalid_utf8(case, response):
    return (operation_key(case.operation) in {
                "POST /api/samples/{sample_id}/assay-results", "POST /api/analysis-runs",
                "POST /api/runs/{run_id}/derived-metrics/recompute",
                "POST /api/runs/{run_id}/samples",
            } and isinstance(case.body, bytes)
            and response.status_code == 400
            and response.json() == {"detail": "There was an error parsing the body"})


def _has_nul(value):
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_nul(key) or _has_nul(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_nul(item) for item in value)
    return False


def _analysis_json_nul(case, response):
    return (operation_key(case.operation) in {
        "POST /api/analysis-runs", "POST /api/runs/{run_id}/derived-metrics/recompute",
    } and isinstance(case.body, dict) and _has_nul(case.body.get("parameters"))
        and response.status_code == 500 and response.text == "Internal Server Error")


def _sample_time_source_length(case, response):
    return (operation_key(case.operation) == "POST /api/runs/{run_id}/samples"
            and isinstance(case.body, dict)
            and isinstance(case.body.get("time_source"), str)
            and len(case.body["time_source"]) > 20
            and response.status_code == 500 and response.text == "Internal Server Error")


def _sample_name_nul(case, response):
    return (operation_key(case.operation) == "POST /api/runs/{run_id}/samples"
            and isinstance(case.body, dict) and _has_nul(case.body.get("sample_name"))
            and response.status_code == 500 and response.text == "Internal Server Error")


def _sample_numeric_timestamp(case, response):
    return (operation_key(case.operation) == "POST /api/runs/{run_id}/samples"
            and isinstance(case.body, dict)
            and type(case.body.get("sample_ts_utc")) in (int, float)
            and response.status_code == 201
            and response.json().get("operation") == "sample.create"
            and response.json().get("result", {}).get("kind") == "sample")


KNOWN = (
    ("accepts-invalid", _sample_numeric_timestamp),
    ("undeclared-status", _invalid_utf8),
    ("server-error", _sample_name_nul), ("undeclared-status", _sample_name_nul),
    ("server-error", _sample_time_source_length),
    ("undeclared-status", _sample_time_source_length),
    ("server-error", _analysis_json_nul), ("undeclared-status", _analysis_json_nul),
    ("body-schema", _known_error), ("body-schema", _naive_sample_dates),
    ("undeclared-status", _duplicate_sample),
    ("server-error", _offset_overflow), ("undeclared-status", _offset_overflow),
)


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_samples_analysis(operation, lane_world):
    """Exercise schema-valid, schema-invalid and missing-resource requests."""
    client, headers, identifiers = lane_world(operation)

    known = (*KNOWN, ("undeclared-status", lambda case, response: _not_found(case, response, identifiers)))

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    def prepare_analysis(case, client, *, missing=False):
        prepare(case, client)
        if operation_key(operation) == "POST /api/analysis-runs":
            case.body = {**case.body, "run_id": identifiers["run_id"][int(missing)]}
            case.body.pop("file_id", None)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, known=known, prepare=prepare_analysis)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, known=known, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, known=known, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def missing_analysis_input(case):
        check_case(case, client, known=known,
                   prepare=lambda case, client: prepare_analysis(case, client, missing=True))

    valid()
    if operation_key(operation) == "POST /api/analysis-runs":
        missing_analysis_input()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


PIN_CASES = [
    ("sample-list-dates", "GET /api/runs/{run_id}/samples", {}, None),
    ("sample-dates", "GET /api/samples/{sample_id}", {}, None),
    ("assay-cursor-error", "GET /api/runs/{run_id}/assay-results", {"after_id": str(uuid4())}, None),
    ("sample-cursor-error", "GET /api/runs/{run_id}/samples", {"after_id": str(uuid4())}, None),
    ("assay-quality-error", "GET /api/runs/{run_id}/assay-results", {"quality": ""}, None),
    ("metric-quality-error", "GET /api/runs/{run_id}/derived-metrics", {"quality": ""}, None),
    ("recompute-quality-error", "POST /api/runs/{run_id}/derived-metrics/recompute", {}, {"quality": ""}),
    ("analysis-quality-error", "POST /api/analysis-runs", {}, {"quality": "", "run_id": "REAL_RUN"}),
    ("assay-metric-error", "POST /api/samples/{sample_id}/assay-results", {},
     {"measurement_type_code": "missing-conformance-metric", "unit_symbol": "g/L", "value_numeric": 1}),
    ("duplicate-sample", "POST /api/runs/{run_id}/samples", {}, {"sample_code": "S-1", "sample_time_hours": 8}),
    ("assay-offset-overflow", "GET /api/samples/{sample_id}/assay-results", {"offset": 9223372036854775808}, None),
]
PIN_CASES += [
    ("sample-numeric-timestamp", "POST /api/runs/{run_id}/samples", {},
     {"sample_code": "numeric-timestamp", "sample_ts_utc": 81}),
    ("sample-invalid-json", "POST /api/runs/{run_id}/samples", {}, b"\x00" * 13),
    ("sample-name-nul", "POST /api/runs/{run_id}/samples", {},
     {"sample_code": "nul-name", "sample_time_hours": 0, "sample_name": "\x00"}),
    ("analysis-invalid-utf8", "POST /api/analysis-runs", {}, b"\x80"),
    ("recompute-invalid-utf8", "POST /api/runs/{run_id}/derived-metrics/recompute", {}, b"\x80"),
    ("sample-time-source-length", "POST /api/runs/{run_id}/samples", {},
     {"sample_code": "time-source-limit", "sample_time_hours": 0, "time_source": "a" * 21}),
    ("sample-offset-overflow", "GET /api/runs/{run_id}/samples", {"offset": 9223372036854775808}, None),
    ("analysis-offset-overflow", "GET /api/analysis-runs", {"offset": 9223372036854775808}, None),
    ("assay-invalid-utf8", "POST /api/samples/{sample_id}/assay-results", {}, b"\x80"),
    ("analysis-parameter-nul", "POST /api/analysis-runs", {}, {"run_id": "REAL_RUN", "parameters": {"\x00": None}}),
    ("recompute-parameter-nul", "POST /api/runs/{run_id}/derived-metrics/recompute", {}, {"parameters": {"\x00": None}}),
]

PIN_CASES += [
    ("missing-" + op.definition.raw["operationId"], operation_key(op), {},
     {"sample_code": "missing-parent", "sample_time_hours": 1}
     if operation_key(op) == "POST /api/runs/{run_id}/samples" else
     {"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 1}
     if operation_key(op) == "POST /api/samples/{sample_id}/assay-results" else
     {} if op.method.upper() == "POST" else None)
    for op in OPERATIONS if op.path_parameters
]
PIN_CASES.append(("missing-analysis-input", "POST /api/analysis-runs", {}, {"file_id": str(uuid4())}))


PIN_REASONS = {
    "sample-numeric-timestamp": "contract-conformance accepts-invalid: #1717",
    "sample-invalid-json": "contract-conformance undeclared-status: malformed JSON; #1561",
    "sample-name-nul": "contract-conformance server-error: #1636",
    "analysis-invalid-utf8": "contract-conformance undeclared-status: #1561",
    "recompute-invalid-utf8": "contract-conformance undeclared-status: #1561",
    'sample-list-dates': "contract-conformance body-schema: #1628",
    'sample-dates': "contract-conformance body-schema: #1628",
    'assay-cursor-error': "contract-conformance body-schema: #1621",
    'sample-cursor-error': "contract-conformance body-schema: #1627",
    'assay-quality-error': "contract-conformance body-schema: #1621",
    'metric-quality-error': "contract-conformance body-schema: #1619",
    'recompute-quality-error': "contract-conformance body-schema: #1619",
    'analysis-quality-error': "contract-conformance body-schema: #1619",
    'assay-metric-error': "contract-conformance body-schema: #1625",
    'duplicate-sample': "contract-conformance undeclared-status: #1626",
    'assay-offset-overflow': "contract-conformance server-error: #1622",
    'missing-get_analysis_run_api_analysis_runs__analysis_run_id__get': "contract-conformance undeclared-status: #1620",
    'missing-list_run_assay_results_api_runs__run_id__assay_results_get': "contract-conformance undeclared-status: #1629",
    'missing-list_run_derived_metrics_api_runs__run_id__derived_metrics_get': "contract-conformance undeclared-status: #1623",
    'missing-recompute_run_derived_metrics_api_runs__run_id__derived_metrics_recompute_post': "contract-conformance undeclared-status: #1624",
    'missing-list_run_samples_api_runs__run_id__samples_get': "contract-conformance undeclared-status: #1629",
    'missing-create_run_sample_api_runs__run_id__samples_post': "contract-conformance undeclared-status: #1632",
    'missing-get_sample_api_samples__sample_id__get': "contract-conformance undeclared-status: #1630",
    'missing-list_sample_assay_results_api_samples__sample_id__assay_results_get': "contract-conformance undeclared-status: #1630",
    'missing-create_assay_result_api_samples__sample_id__assay_results_post': "contract-conformance undeclared-status: #1631",
    'missing-analysis-input': "contract-conformance undeclared-status: #1618",
    'sample-offset-overflow': "contract-conformance server-error: #1633",
    'analysis-offset-overflow': "contract-conformance server-error: #1634",
    'assay-invalid-utf8': "contract-conformance undeclared-status: #1561",
    'analysis-parameter-nul': "contract-conformance server-error: #1635",
    'recompute-parameter-nul': "contract-conformance server-error: #1635",
    'sample-time-source-length': "contract-conformance server-error: #1636",
}


@pytest.mark.parametrize("pin,key,query,body", [
    pytest.param(*case, id=case[0],
                 marks=pytest.mark.xfail(strict=True, reason=PIN_REASONS[case[0]]))
    for case in PIN_CASES
])
def test_pin_samples_analysis(pin, key, query, body, lane_world):
    """Pin one minimized response-contract defect without a broad exclusion."""
    operation = next(op for op in OPERATIONS if operation_key(op) == key)
    client, headers, identifiers = lane_world(operation)
    path_parameters = {parameter.name: identifiers[parameter.name][int(pin.startswith("missing-"))]
                       for parameter in operation.path_parameters}
    headers = {**headers, "Idempotency-Key": str(uuid4())}
    kwargs = {"path_parameters": path_parameters, "query": query, "headers": headers}
    if body is not None:
        kwargs["body"] = {name: identifiers["run_id"][0] if value == "REAL_RUN" else value
                          for name, value in body.items()} if isinstance(body, dict) else body
        kwargs["media_type"] = "application/json"
    if pin == "sample-numeric-timestamp":
        kwargs["body"]["sample_code"] = f"numeric-ts-{uuid4().hex}"
    case = operation.Case(**kwargs)
    check_case(case, client, invalid_body=pin == "sample-numeric-timestamp")
