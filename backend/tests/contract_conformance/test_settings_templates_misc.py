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
    refusal,
    registered,
    schema,
    send,
    settings,
)
from tests.contract_conformance._misc_cases import (
    _missing_key,
    _missing_query_resource,
    _principal,
    _query_validation,
    _template_slots,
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


MISSING = str(uuid4())
QUERIES = ("POST /api/scientific-queries", "POST /api/scientific-queries/estimate")
TEMPLATES = ("POST /api/templates/{key}/preview", "POST /api/templates/{key}/instantiate")


def test_queries_and_templates_for_a_missing_row_answer_not_found(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    series = {
        "kind": "series",
        "run_ids": [MISSING],
        "series_representation": "acquisition-v1",
    }
    bindings = {
        "run_ids": [str(series_study.run_ids[0]), MISSING],
        "metric_id": str(series_study.catalogue["metric_id"]),
        "title": "0",
        "narrative": "0",
    }
    template = {"key": "run-comparison:v2"}
    absent = send(client, headers, "GET /api/templates/{key}")
    answers = {"GET template": refusal(absent)}
    for key in QUERIES:
        for body in (series, {"kind": "responses", "experiment_id": MISSING}):
            answers[key, body["kind"]] = refusal(send(client, headers, key, body=body))
    for key in TEMPLATES:
        absent = send(client, headers, key, body={"bindings": {}})
        answers[key, "template"] = refusal(absent)
        response = send(client, headers, key, path=template, body={"bindings": bindings})
        answers[key, "run"] = refusal(response)
    assert answers == dict.fromkeys(answers, (404, "not_found"))

    short = {**bindings, "run_ids": bindings["run_ids"][:1]}
    for key in TEMPLATES:
        for bound, code in (
            ({}, "template_binding_incomplete"),
            ({"experiment_id": MISSING}, "template_slot_unknown"),
            (short, "template_slot_too_small"),
        ):
            response = send(client, headers, key, path=template, body={"bindings": bound})
            assert refusal(response) == (422, code), key
        for body in ({}, b"\0"):
            response = send(client, headers, key, path=template, body=body, invalid_body=True)
            assert refusal(response) == (422, "invalid_template_request"), key


def test_query_refusals_conform(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    table = {"kind": "table", "experiment_id": str(series_study.experiment_id)}
    oversized = {
        "kind": "series",
        "run_ids": [str(series_study.run_ids[0])],
        "series_representation": "acquisition-v1",
        "event_anchor": "a" * 65_536,
    }
    for key in QUERIES:
        ungrouped = send(client, headers, key, body={**table, "group_by": "treatment"})
        assert refusal(ungrouped) == (422, "invalid_scientific_query"), key
        refused = send(client, headers, key, body=oversized)
        assert refusal(refused) == (413, "scientific_query_refused"), key


def test_setting_and_convention_requests_conform(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    version = "GET /api/analysis-conventions/{version}"
    assert send(client, headers, "GET /api/analysis-conventions").status_code == 200
    assert send(client, headers, version, path={"version": 1}).status_code == 200
    assert send(client, headers, version, path={"version": 999}).status_code == 404
    unselected = {**headers, "X-Workspace-ID": "null"}
    capabilities = send(client, unselected, "GET /api/capabilities")
    assert refusal(capabilities) == (422, "invalid_workspace_id")
    assert refusal(send(client, headers, "GET /api/settings/{key}")) == (404, "setting_not_found")

    admin = _principal(series_study, schema["/api/settings/{key}"]["put"])
    written = send(
        authed_client(series_study, admin),
        authorized_headers(admin),
        "PUT /api/settings/{key}",
        body={"value": False},
    )
    assert refusal(written) == (404, "setting_not_found")
