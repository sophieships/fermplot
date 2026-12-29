"""Golden-contract coverage for settings, templates and administrative queries."""

from uuid import uuid4

import pytest
from hypothesis import given

from app.services import scientific_admission
from tests.contract_conformance._harness import (
    assert_nul_refused,
    authorized_headers,
    cases,
    check_case,
    operation_key,
    operations,
    registered,
    schema,
    settings,
)
from tests.contract_conformance._misc_cases import (
    AUDIT_OPERATIONS,
    QUERY_OPERATIONS,
    TEMPLATE_OPERATIONS,
    _missing_key,
    _missing_query_resource,
    _principal,
    _query_validation,
    _template_slots,
    json_case,
    template_case,
)

pytestmark = pytest.mark.integration
OPERATIONS = [
    op
    for op in operations()
    if operation_key(op)
    in {
        "GET /api/analysis-conventions",
        "GET /api/analysis-conventions/{version}",
        "GET /api/audit-logs",
        "GET /api/workspace-audit-logs",
        "GET /api/workspace-export",
        "GET /api/docs/schema",
        "GET /api/docs/schema/tables",
        "GET /api/settings/timezone/default",
        "GET /api/settings/{key}",
        "PUT /api/settings/{key}",
        "GET /api/templates",
        "GET /api/templates/{key}",
        "POST /api/templates/{key}/preview",
        "POST /api/templates/{key}/instantiate",
        "POST /api/scientific-queries",
        "POST /api/scientific-queries/estimate",
    }
]


@pytest.fixture(autouse=True)
def preparation_budget(monkeypatch):
    for scope in scientific_admission.PREPARATION_MINUTE_LIMITS:
        monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, scope, 100000)


KNOWN = (("body-schema", _template_slots), ("body-schema", _query_validation))


@pytest.fixture
def known_other_classes(defect_class):
    return tuple(rule for rule in KNOWN if rule[0] != defect_class)


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_settings_templates_misc(operation, series_study, authed_client, ids):
    actor = _principal(series_study, operation)
    client = authed_client(series_study, actor)
    identifiers = ids(series_study)
    identifiers["version"] = (1, 999)
    identifiers["key"] = (
        "run-comparison:v2" if "/templates" in operation.path else "default_timezone",
        "missing-conformance-key",
    )
    headers = authorized_headers(actor)

    def not_found(case, response):
        if operation.path == "/api/analysis-conventions/{version}":
            return case.path_parameters["version"] == 999
        return _missing_key(case, response) or _missing_query_resource(case, response, series_study)

    passes = [(False, False)]
    if operation.path_parameters:
        passes.append((True, False))
    if any(body.is_negatable for body in operation.body):
        passes.append((False, True))

    def exercise_pass(missing, invalid_body):
        @settings
        @given(
            case=cases(
                operation, identifiers, missing=missing, invalid_body=invalid_body, headers=headers
            )
        )
        def exercise(case):
            case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
            check_case(case, client, invalid_body=invalid_body, known=KNOWN, not_found=not_found)

        exercise()

    for missing, invalid_body in passes:
        exercise_pass(missing, invalid_body)


@pytest.mark.parametrize("version, status", [(None, 200), (1, 200), (999, 404)])
def test_pin_analysis_conventions(version, status, series_study, authed_client):
    if version is None:
        operation = schema["/api/analysis-conventions"]["get"]
        path_parameters = {}
    else:
        operation = schema["/api/analysis-conventions/{version}"]["get"]
        path_parameters = {"version": version}
    case = operation.Case(
        path_parameters=path_parameters, headers=authorized_headers(series_study.actor)
    )
    response = check_case(case, authed_client(series_study))
    assert response.status_code == status


def test_pin_invalid_workspace_capabilities(series_study, authed_client):
    operation = schema["/api/capabilities"]["get"]
    case = operation.Case(
        headers={**authorized_headers(series_study.actor), "X-Workspace-ID": "null"}
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize(
    "operation",
    [
        registered(schema["/api/settings/{key}"]["get"]),
        registered(schema["/api/settings/{key}"]["put"]),
        registered(schema["/api/templates/{key}"]["get"]),
        registered(schema["/api/templates/{key}/preview"]["post"]),
        registered(schema["/api/templates/{key}/instantiate"]["post"]),
    ],
)
def test_pin_missing_key(operation, series_study, authed_client):
    actor = _principal(series_study, operation)
    kwargs = {
        "path_parameters": {"key": "missing-conformance-key"},
        "headers": {**authorized_headers(actor), "Idempotency-Key": str(uuid4())},
    }
    if operation.method == "put":
        kwargs.update(body={"value": False}, media_type="application/json")
    elif operation.method == "post":
        kwargs.update(body={"bindings": {}}, media_type="application/json")
    response = check_case(operation.Case(**kwargs), authed_client(series_study, actor))
    code = "setting_not_found" if operation.path.startswith("/api/settings/") else "not_found"
    assert (response.status_code, response.json()) == (404, {"detail": {"code": code}})


@pytest.mark.parametrize("operation", AUDIT_OPERATIONS)
@pytest.mark.parametrize("defect_class", ["server-error", "undeclared-status"])
def test_pin_audit_offset(
    operation, defect_class, series_study, authed_client, known_other_classes
):
    actor = _principal(series_study, operation)
    case = operation.Case(query={"offset": 9223372036854775808}, headers=authorized_headers(actor))
    response = check_case(case, authed_client(series_study, actor), known=known_other_classes)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_missing_query_experiment(operation, series_study, authed_client):
    case = json_case(operation, series_study, {"kind": "responses", "experiment_id": str(uuid4())})
    response = check_case(case, authed_client(series_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


def test_pin_setting_nul(series_study, authed_client):
    operation = schema["/api/settings/{key}"]["put"]
    actor = _principal(series_study, operation)
    case = operation.Case(
        path_parameters={"key": "default_timezone"},
        body={"value": {"\0": None}},
        media_type="application/json",
        headers=authorized_headers(actor),
    )
    assert_nul_refused(check_case(case, authed_client(series_study, actor)), "body", "value", "\0")


@pytest.mark.parametrize("operation", TEMPLATE_OPERATIONS)
def test_pin_incomplete_template(operation, series_study, authed_client):
    case = template_case(operation, series_study, {"bindings": {}})
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", AUDIT_OPERATIONS)
def test_pin_audit_target_nul(operation, series_study, authed_client):
    actor = _principal(series_study, operation)
    case = operation.Case(query={"target_id": "\0"}, headers=authorized_headers(actor))
    assert_nul_refused(check_case(case, authed_client(series_study, actor)), "query", "target_id")


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_missing_query_run(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "series",
            "run_ids": [str(uuid4())],
            "series_representation": "acquisition-v1",
        },
    )
    response = check_case(case, authed_client(series_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_oversized_query_request(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "series",
            "run_ids": [str(series_study.run_ids[0])],
            "series_representation": "acquisition-v1",
            "event_anchor": "a" * 65_536,
        },
    )
    response = check_case(case, authed_client(series_study))
    assert (response.status_code, response.json()) == (
        413,
        {
            "detail": {
                "code": "scientific_query_refused",
                "refusals": [{"limit": "request_bytes", "requested": 65_663, "allowed": 65_536}],
            }
        },
    )


@pytest.mark.parametrize("operation", TEMPLATE_OPERATIONS)
def test_pin_unknown_template_slot(operation, series_study, authed_client):
    case = template_case(operation, series_study, {"bindings": {"experiment_id": str(uuid4())}})
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_duplicate_query_quality(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "series",
            "run_ids": [str(series_study.run_ids[0])],
            "series_representation": "acquisition-v1",
            "quality": ["bad", "bad"],
        },
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_query_factor_selection(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "table",
            "experiment_id": str(series_study.experiment_id),
            "factor_version_ids": [],
        },
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", TEMPLATE_OPERATIONS)
def test_pin_template_short_run_list(operation, series_study, authed_client):
    case = template_case(
        operation,
        series_study,
        {
            "bindings": {
                "run_ids": [str(series_study.run_ids[0])],
                "metric_id": str(series_study.catalogue["metric_id"]),
                "title": "0",
                "narrative": "0",
            }
        },
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", TEMPLATE_OPERATIONS)
def test_pin_template_missing_run(operation, series_study, authed_client):
    case = template_case(
        operation,
        series_study,
        {
            "bindings": {
                "run_ids": [str(series_study.run_ids[0]), str(uuid4())],
                "metric_id": str(series_study.catalogue["metric_id"]),
                "title": "0",
                "narrative": "0",
            }
        },
    )
    response = check_case(case, authed_client(series_study))
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_query_competing_sort(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "table",
            "experiment_id": str(series_study.experiment_id),
            "sort": {"kind": "block", "direction": "asc"},
            "sort_response_id": str(uuid4()),
        },
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_query_grouping(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "table",
            "experiment_id": str(series_study.experiment_id),
            "group_by": "treatment",
        },
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("suffix", ["preview", "instantiate"])
def test_pin_template_missing_bindings(suffix, series_study, authed_client):
    operation = schema[f"/api/templates/{{key}}/{suffix}"]["post"]
    case = template_case(operation, series_study, {})
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_query_factor_filter(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "table",
            "experiment_id": str(series_study.experiment_id),
            "value_filter": {
                "kind": "factor",
                "factor_version_id": str(uuid4()),
                "operator": "eq",
                "value": ".0",
            },
        },
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize(
    "suffix,body",
    [
        pytest.param("instantiate", {"bindings": {"response_id": ""}}, id="invalid-response-id"),
        pytest.param(
            "instantiate", {"bindings": {"response_id": "0"}}, id="nonempty-invalid-response-id"
        ),
        pytest.param("preview", {"bindings": {"": None}}, id="unknown-binding-field"),
        pytest.param(
            "instantiate", {"bindings": {"experiment_id": ""}}, id="invalid-experiment-id"
        ),
        pytest.param(
            "preview",
            {"bindings": {"acquisition_ids": False, "experiment_id": False}},
            id="boolean-bindings",
        ),
    ],
)
def test_pin_template_binding(suffix, body, series_study, authed_client):
    case = template_case(schema[f"/api/templates/{{key}}/{suffix}"]["post"], series_study, body)
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_query_factor_sort(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "table",
            "experiment_id": str(series_study.experiment_id),
            "sort": {"kind": "factor", "direction": "asc", "factor_version_id": str(uuid4())},
        },
    )
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", QUERY_OPERATIONS)
def test_pin_query_competing_direction(operation, series_study, authed_client):
    case = json_case(
        operation,
        series_study,
        {
            "kind": "table",
            "experiment_id": str(series_study.experiment_id),
            "sort": {"kind": "block", "direction": "asc"},
            "direction": "desc",
        },
    )
    check_case(case, authed_client(series_study))
