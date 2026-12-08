"""A response batch that breaks an objective, catalogue or dimensionless rule stores nothing."""

from uuid import uuid4

import pytest

from tests.response_fixtures import (
    _experiment_with_runs,
    _put_responses,
    _spec,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def _assert_refused(client, experiment_id, catalogue, response, pointer, code):
    refused = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
                {"label": "Acetate", "position": 2, **response},
            ]
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "design_validation_failed",
        "errors": [{"pointer": f"/responses/1{pointer}", "code": code}],
        "error_total": 1,
    }
    assert client.get(f"/api/experiments/{experiment_id}/responses").json()["responses"] == []


def test_new_responses_default_to_descriptive_raw_and_non_primary(responses):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=1)
    created = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Product", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
                {"label": "Acetate", "position": 2, "spec": _spec(catalogue)},
            ]
        },
    )
    assert created.status_code == 200, created.text

    listed = client.get(f"/api/experiments/{experiment_id}/responses").json()["responses"]
    response = next(item for item in listed if item["label"] == "Acetate")
    assert response["objective"] == "descriptive"
    assert response["analysis_scale"] == "raw"
    assert response["is_primary"] is False


def test_response_batch_refuses_an_extra_field(responses):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=1)
    refused = _put_responses(
        client,
        experiment_id,
        {
            "responses": [{"label": "Titer", "position": 1, "spec": _spec(catalogue)}],
            "unexpected": True,
        },
    )
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "response_validation_failed"
    assert {"pointer": "/unexpected", "code": "extra_forbidden"} in detail["errors"]


@pytest.mark.parametrize(
    ("objective", "pointer", "code"),
    [
        ({"objective": "target"}, "/target_value", "target_value_objective_mismatch"),
        (
            {"objective": "maximize", "target_value": "2"},
            "/target_value",
            "target_value_objective_mismatch",
        ),
        ({"objective": "within_range", "range_low": "1"}, "/range_low", "range_required"),
        (
            {"objective": "within_range", "range_low": "3", "range_high": "2"},
            "/range_high",
            "range_order",
        ),
        ({"objective": "minimize", "range_high": "2"}, "/range_low", "range_objective_mismatch"),
    ],
)
def test_an_objective_without_its_values_is_refused(responses, objective, pointer, code):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=1)
    _assert_refused(
        client, experiment_id, catalogue, {**objective, "spec": _spec(catalogue)}, pointer, code
    )


def _unknown_metric(catalogue):
    return {**_spec(catalogue), "input": {"metric_id": str(uuid4()), "source_kind": "measurements"}}


def _unknown_output_unit(catalogue):
    return {**_spec(catalogue), "output": {"unit_id": str(uuid4())}}


def _rate_basis(input_basis):
    def spec(catalogue):
        return {
            **_spec(catalogue),
            "calculation": {"method": "rate:v1", "parameters": {"input_basis": input_basis}},
        }

    return spec


def _unknown_rate_basis(catalogue):
    return _rate_basis({"unit_id": str(uuid4())})(catalogue)


def _dimensionless_output(catalogue):
    return {**_spec(catalogue), "output": {"unit_id": None, "dimensionless": True}}


@pytest.mark.parametrize(
    ("spec", "pointer", "code"),
    [
        (_unknown_metric, "/spec/input/metric_id", "metric_unknown"),
        (_unknown_output_unit, "/spec/output/unit_id", "unit_unknown"),
        (_unknown_rate_basis, "/spec/calculation/parameters/input_basis/unit_id", "unit_unknown"),
        (_dimensionless_output, "/spec/output/dimensionless", "dimensionless_unsupported"),
        (
            _rate_basis({"unit_id": None, "dimensionless": True}),
            "/spec/calculation/parameters/input_basis/dimensionless",
            "dimensionless_unsupported",
        ),
    ],
)
def test_an_unknown_catalogue_entry_or_a_dimensionless_identity_is_refused(
    responses, spec, pointer, code
):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=1)
    _assert_refused(client, experiment_id, catalogue, {"spec": spec(catalogue)}, pointer, code)
