"""Named response authoring uses the server's harvest titer definition."""

from uuid import uuid4

import pytest

from app.schemas.response_templates import quantity_issue
from app.schemas.scientific_specs import ScientificSpecV1
from tests.response_fixtures import _experiment_with_runs, _put_responses, _spec, _versions
from tests.response_fixtures import responses as responses


@pytest.fixture
def harvest_spec():
    spec = _spec({"metric_id": uuid4(), "unit_id": uuid4()}, "event_value:v1")
    spec["input"].update(source_kind="assay_results", titer_basis="concentration")
    spec["selection"] = {
        "window": {
            "kind": "event",
            "event": {"policy": "unique_event_kind:v1", "event_kind": "final_harvest"},
        }
    }
    spec["calculation"]["parameters"] = {
        "selection": "prior",
        "tolerance_hours": 4,
        "tolerance_rule": "event_value_tolerance_by_source:v1",
    }
    return spec


@pytest.mark.parametrize(
    ("field", "replacement", "pointer"),
    [
        ("calculation", {"method": "last:v1"}, "/calculation/method"),
        (
            "selection",
            {
                "window": {
                    "kind": "event",
                    "event": {"policy": "unique_event_kind:v1", "event_kind": "induction"},
                }
            },
            "/selection/window",
        ),
        (
            "calculation",
            {
                "method": "event_value:v1",
                "parameters": {"selection": "prior", "tolerance_hours": 4},
            },
            "/calculation/parameters/tolerance_rule",
        ),
        ("input", {"titer_basis": None}, "/input/titer_basis"),
        ("input", {"titer_basis": "active_titer"}, "/input/titer_basis"),
    ],
)
def test_harvest_titer_refuses_changes_to_fixed_fields(harvest_spec, field, replacement, pointer):
    harvest_spec[field].update(replacement)
    if harvest_spec["calculation"]["method"] == "last:v1":
        harvest_spec["calculation"].pop("parameters")
        harvest_spec["selection"] = {"window": {"kind": "all"}}
    spec = ScientificSpecV1.model_validate(harvest_spec)

    issue = quantity_issue("harvest_titer", spec, "/spec", declared_basis="concentration")

    assert issue is not None
    assert issue["pointer"] == f"/spec{pointer}"
    assert issue["code"] == "response_quantity_mismatch"
    assert issue["message"]


@pytest.mark.core
@pytest.mark.integration
def test_harvest_titer_refuses_nearest_on_create_and_edit(responses, harvest_spec):
    client, engine, _, catalogue = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    harvest_spec["input"]["metric_id"] = str(catalogue["metric_id"])
    harvest_spec["output"]["unit_id"] = str(catalogue["unit_id"])
    parameters = harvest_spec["calculation"]["parameters"]
    titer = {
        "label": "Product at harvest",
        "position": 1,
        "is_primary": True,
        "quantity": "harvest_titer",
    }
    error = {
        "pointer": "/responses/0/spec/calculation/parameters/selection",
        "code": "response_quantity_mismatch",
        "message": "A harvest titer takes the last eligible value at or before harvest.",
    }

    parameters["selection"] = "nearest"
    refused = _put_responses(client, experiment, {"responses": [{**titer, "spec": harvest_spec}]})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["errors"] == [error]
    assert _versions(client, experiment) == {}

    parameters["selection"] = "prior"
    created = _put_responses(client, experiment, {"responses": [{**titer, "spec": harvest_spec}]})
    assert created.status_code == 200, created.text
    stored = _versions(client, experiment)["Product at harvest"]
    assert stored["quantity"] == "harvest_titer"

    parameters["selection"] = "nearest"
    edit = {"id": stored["id"], "spec": harvest_spec}
    refused = _put_responses(client, experiment, {"responses": [edit]})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["errors"] == [error]
    assert _versions(client, experiment)["Product at harvest"] == stored

    refused = _put_responses(client, experiment, {"responses": [{**edit, "quantity": None}]})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["errors"] == [
        {
            "pointer": "/responses/0/quantity",
            "code": "response_quantity_immutable",
            "message": "An existing response keeps its named quantity.",
        }
    ]
    assert _versions(client, experiment)["Product at harvest"] == stored


@pytest.mark.integration
def test_served_template_authors_a_harvest_titer(responses):
    client, engine, _, catalogue = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    reply = client.get("/api/analysis-choices")
    assert reply.status_code == 200, reply.text
    authoring = reply.json()["response_authoring"]
    [template] = authoring["templates"]
    source = template["source_kind"]
    spec = _spec(catalogue, template["method"])
    spec["input"].update(source_kind=source, titer_basis=template["titer_basis"])
    spec["selection"] = {"window": template["window"]}
    spec["calculation"]["parameters"] = {
        "selection": template["selection"],
        "tolerance_hours": authoring["event_tolerance"][source]["default_hours"],
        "tolerance_rule": template["tolerance_rule"],
    }
    titer = {
        "label": template["label"],
        "position": 1,
        "is_primary": True,
        "quantity": template["quantity"],
        "spec": spec,
    }

    created = _put_responses(client, experiment, {"responses": [titer]})

    assert created.status_code == 200, created.text
    stored = _versions(client, experiment)["Harvest titer"]
    assert stored["active_spec"]["spec"]["calculation"]["parameters"]["tolerance_hours"] == 4
