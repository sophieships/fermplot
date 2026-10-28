"""Golden-contract coverage for settings, templates and administrative queries."""

from uuid import uuid4

import pytest
from hypothesis import given

from app.services import scientific_admission

from tests.contract_conformance._harness import (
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
    _audit_overflow,
    _audit_target_nul,
    _body_parser,
    _missing_key,
    _missing_query_resource,
    _principal,
    _query_validation,
    _setting_nul,
    _template_slots,
)

pytestmark = pytest.mark.integration
OPERATIONS = [op for op in operations() if operation_key(op) in {
    "GET /api/audit-logs", "GET /api/audit-logs/verify",
    "GET /api/workspace-audit-logs", "GET /api/docs/schema",
    "GET /api/docs/schema/tables", "GET /api/settings/timezone/default",
    "GET /api/settings/{key}", "PUT /api/settings/{key}",
    "GET /api/templates", "GET /api/templates/{key}",
    "POST /api/templates/{key}/preview", "POST /api/templates/{key}/instantiate",
    "POST /api/scientific-queries", "POST /api/scientific-queries/estimate",
}]


@pytest.fixture(autouse=True)
def preparation_budget(monkeypatch):
    for scope in scientific_admission.PREPARATION_MINUTE_LIMITS:
        monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, scope, 100000)


KNOWN = (("undeclared-status", _missing_key), ("server-error", _audit_overflow),
         ("undeclared-status", _audit_overflow), ("body-schema", _template_slots),
         ("server-error", _setting_nul), ("undeclared-status", _setting_nul), ("server-error", _audit_target_nul),
         ("undeclared-status", _audit_target_nul), ("undeclared-status", _body_parser), ("body-schema", _query_validation))


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_settings_templates_misc(operation, series_study, authed_client, ids):
    actor = _principal(series_study, operation)
    client = authed_client(series_study, actor)
    identifiers = ids(series_study)
    identifiers["key"] = (
        "run-comparison:v1" if "/templates" in operation.path else "default_timezone",
        "missing-conformance-key",
    )
    headers = authorized_headers(actor)
    known = (*KNOWN, ("undeclared-status", lambda case, response:
                      _missing_query_resource(case, response, series_study)))

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


@pytest.mark.xfail(strict=True, reason="#1555: invalid workspace selector response schema")
def test_pin_invalid_workspace_capabilities(series_study, authed_client):
    operation = schema["/api/capabilities"]["get"]
    case = operation.Case(headers={**authorized_headers(series_study.actor),
                                   "X-Workspace-ID": "null"})
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", [registered(schema["/api/settings/{key}"][method], marks=pytest.mark.xfail(strict=True, reason="#1556: undeclared missing setting404"))
                                        for method in ("get", "put")] + [
    registered(schema["/api/templates/{key}"]["get"], marks=pytest.mark.xfail(strict=True, reason="#1557: undeclared missing template404")),
    registered(schema["/api/templates/{key}/preview"]["post"], marks=pytest.mark.xfail(strict=True, reason="#1557: undeclared missing template404")),
    registered(schema["/api/templates/{key}/instantiate"]["post"], marks=pytest.mark.xfail(strict=True, reason="#1557: undeclared missing template404")),
])
def test_pin_missing_key(operation, series_study, authed_client):
    actor = _principal(series_study, operation)
    kwargs = {"path_parameters": {"key": "missing-conformance-key"},
              "headers": {**authorized_headers(actor), "Idempotency-Key": str(uuid4())}}
    if operation.method == "put":
        kwargs.update(body={"value": False}, media_type="application/json")
    elif operation.method == "post":
        kwargs.update(body={"bindings": {}}, media_type="application/json")
    check_case(operation.Case(**kwargs), authed_client(series_study, actor))


@pytest.mark.parametrize("operation", [registered(schema[path]["get"]) for path in (
    "/api/audit-logs", "/api/workspace-audit-logs",
)])
@pytest.mark.parametrize("defect_class", ["server-error", "undeclared-status"])
@pytest.mark.xfail(strict=True, reason="#1558: audit offset overflows bigint")
def test_pin_audit_offset(operation, defect_class, series_study, authed_client):
    actor = _principal(series_study, operation)
    case = operation.Case(query={"offset": 9223372036854775808}, headers=authorized_headers(actor))
    known = tuple((name, _audit_overflow) for name in ("server-error", "undeclared-status")
                  if name != defect_class)
    check_case(case, authed_client(series_study, actor), known=known)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="#1573: undeclared missing experiment404")
def test_pin_missing_query_experiment(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "responses", "experiment_id": str(uuid4())},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("defect_class", ["server-error", "undeclared-status"])
@pytest.mark.xfail(strict=True, reason="#1593: setting JSONB value NUL returns500")
def test_pin_setting_nul(defect_class, series_study, authed_client):
    operation = schema["/api/settings/{key}"]["put"]
    actor = _principal(series_study, operation)
    case = operation.Case(path_parameters={"key": "default_timezone"}, body={"value": {"\0": None}},
                          media_type="application/json", headers=authorized_headers(actor))
    known = tuple((name, _setting_nul) for name in ("server-error", "undeclared-status")
                  if name != defect_class)
    check_case(case, authed_client(series_study, actor), known=known)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/templates/{key}/preview", "/api/templates/{key}/instantiate",
)])
@pytest.mark.xfail(strict=True, reason="#1594: incomplete template422 response schema")
def test_pin_incomplete_template(operation, series_study, authed_client):
    case = operation.Case(path_parameters={"key": "run-comparison:v1"}, body={"bindings": {}},
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", [registered(schema[path]["get"]) for path in (
    "/api/audit-logs", "/api/workspace-audit-logs",
)])
@pytest.mark.xfail(strict=True, reason="#1682 server-error: audit target_id NUL returns500")
def test_pin_audit_target_nul(operation, series_study, authed_client):
    actor = _principal(series_study, operation)
    case = operation.Case(query={"target_id": "\0"}, headers=authorized_headers(actor))
    check_case(case, authed_client(series_study, actor), known=(("undeclared-status", _audit_target_nul),))


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="#1573 undeclared-status: missing series run404")
def test_pin_missing_query_run(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "series", "run_ids": [str(uuid4())],
                               "series_representation": "acquisition-v1"},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.xfail(strict=True, reason="#1561 undeclared-status: malformed JSON400")
def test_pin_setting_parser(series_study, authed_client):
    operation = schema["/api/settings/{key}"]["put"]
    actor = _principal(series_study, operation)
    case = operation.Case(path_parameters={"key": "default_timezone"}, body=b"\0" * 9,
                          media_type="application/json", headers=authorized_headers(actor))
    check_case(case, authed_client(series_study, actor), invalid_body=True)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/templates/{key}/preview", "/api/templates/{key}/instantiate",
)])
@pytest.mark.xfail(strict=True, reason="#1594 body-schema: unknown template slot422 response")
def test_pin_unknown_template_slot(operation, series_study, authed_client):
    case = operation.Case(path_parameters={"key": "run-comparison:v1"},
                          body={"bindings": {"experiment_id": str(uuid4())}},
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: duplicate query quality422; #1606")
def test_pin_duplicate_query_quality(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "series", "run_ids": [str(series_study.run_ids[0])],
                               "series_representation": "acquisition-v1", "quality": ["bad", "bad"]},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="#1606 contract-conformance body-schema: factor selection without condition kind422")
def test_pin_query_factor_selection(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "table", "experiment_id": str(series_study.experiment_id),
                               "factor_version_ids": []},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.xfail(strict=True, reason="#1606 contract-conformance body-schema: malformed template instantiation422")
def test_pin_template_parser(series_study, authed_client):
    operation = schema["/api/templates/{key}/instantiate"]["post"]
    case = operation.Case(path_parameters={"key": "run-comparison:v1"}, body=b"\0",
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/templates/{key}/preview", "/api/templates/{key}/instantiate",
)])
@pytest.mark.xfail(strict=True, reason="#1594 contract-conformance body-schema: template run selection too small422")
def test_pin_template_short_run_list(operation, series_study, authed_client):
    case = operation.Case(path_parameters={"key": "run-comparison:v1"},
                          body={"bindings": {"run_ids": [str(series_study.run_ids[0])],
                                             "metric_id": str(series_study.catalogue["metric_id"]),
                                             "title": "0", "narrative": "0"}},
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: competing query sort fields422; #1606")
def test_pin_query_competing_sort(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "table", "experiment_id": str(series_study.experiment_id),
                               "sort": {"kind": "block", "direction": "asc"},
                               "sort_response_id": str(uuid4())},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("suffix,payload", [
    pytest.param("instantiate", b"\0" * 13, id="instantiate", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance undeclared-status: template parser400; #1561")),
    pytest.param("preview", b"\0", id="preview", marks=pytest.mark.xfail(
        strict=True, reason="contract-conformance body-schema: malformed template preview422; #1606")),
])
def test_pin_template_parser_branches(suffix, payload, series_study, authed_client):
    operation = schema[f"/api/templates/{{key}}/{suffix}"]["post"]
    case = operation.Case(path_parameters={"key": "run-comparison:v1"}, body=payload,
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: grouping without condition kind422; #1606")
def test_pin_query_grouping(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "table", "experiment_id": str(series_study.experiment_id),
                               "group_by": "treatment"},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("suffix", ["preview", "instantiate"])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: missing template bindings422; #1606")
def test_pin_template_missing_bindings(suffix, series_study, authed_client):
    operation = schema[f"/api/templates/{{key}}/{suffix}"]["post"]
    case = operation.Case(path_parameters={"key": "run-comparison:v1"}, body={},
                          media_type="application/json", headers={**authorized_headers(series_study.actor),
                                                                  "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: factor filter without condition kind; #1606")
def test_pin_query_factor_filter(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "table", "experiment_id": str(series_study.experiment_id),
                               "value_filter": {"kind": "factor", "factor_version_id": str(uuid4()),
                                                "operator": "eq", "value": ".0"}},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("suffix,body", [
    pytest.param("instantiate", {"bindings": {"response_id": ""}}, id="invalid-response-id",
                 marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: invalid binding UUID; #1606")),
    pytest.param("instantiate", {"bindings": {"response_id": "0"}}, id="nonempty-invalid-response-id",
                 marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: invalid response binding; #1606")),
    pytest.param("preview", {"bindings": {"": None}}, id="unknown-binding-field",
                 marks=pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: unknown binding field; #1606")),
    pytest.param("instantiate", {"bindings": {"experiment_id": ""}}, id="invalid-experiment-id",
                 marks=pytest.mark.xfail(strict=True, reason="body-schema: invalid experiment binding; issue TBD")),
    pytest.param("preview", {"bindings": {"acquisition_ids": False, "experiment_id": False}}, id="boolean-bindings",
                 marks=pytest.mark.xfail(strict=True, reason="body-schema: boolean binding types; issue TBD")),
    pytest.param("preview", b"\x80", id="malformed-preview",
                 marks=pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: preview parser400; #1561")),
])
def test_pin_template_binding_and_parser(suffix, body, series_study, authed_client):
    case = schema[f"/api/templates/{{key}}/{suffix}"]["post"].Case(
        path_parameters={"key": "run-comparison:v1"}, body=body, media_type="application/json",
        headers={**authorized_headers(series_study.actor), "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(series_study), invalid_body=True)


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: factor sort without condition kind; #1606")
def test_pin_query_factor_sort(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "table", "experiment_id": str(series_study.experiment_id),
                               "sort": {"kind": "factor", "direction": "asc",
                                        "factor_version_id": str(uuid4())}},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))


@pytest.mark.parametrize("operation", [registered(schema[path]["post"]) for path in (
    "/api/scientific-queries", "/api/scientific-queries/estimate",
)])
@pytest.mark.xfail(strict=True, reason="body-schema: competing query sort directions; issue TBD")
def test_pin_query_competing_direction(operation, series_study, authed_client):
    case = operation.Case(body={"kind": "table", "experiment_id": str(series_study.experiment_id),
                               "sort": {"kind": "block", "direction": "asc"}, "direction": "desc"},
                          media_type="application/json", headers=authorized_headers(series_study.actor))
    check_case(case, authed_client(series_study))
