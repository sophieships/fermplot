"""A response batch with a mismatched objective or an unknown catalogue entry stores nothing."""

from uuid import uuid4

import pytest

from tests.response_fixtures import (
    _experiment_with_runs,
    _put_responses,
    _spec,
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


def _unknown_rate_basis(catalogue):
    return {
        **_spec(catalogue),
        "calculation": {
            "method": "rate:v1",
            "parameters": {"input_basis": {"unit_id": str(uuid4())}},
        },
    }


@pytest.mark.parametrize(
    ("spec", "pointer", "code"),
    [
        (_unknown_metric, "/spec/input/metric_id", "metric_unknown"),
        (_unknown_output_unit, "/spec/output/unit_id", "unit_unknown"),
        (_unknown_rate_basis, "/spec/calculation/parameters/input_basis/unit_id", "unit_unknown"),
    ],
)
def test_a_spec_naming_an_unknown_metric_or_unit_is_refused(responses, spec, pointer, code):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=1)
    _assert_refused(client, experiment_id, catalogue, {"spec": spec(catalogue)}, pointer, code)
