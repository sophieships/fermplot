"""Named response authoring uses the server's harvest titer definition."""

from uuid import uuid4

import pytest

from app.schemas.response_templates import quantity_issue
from app.schemas.scientific_specs import ScientificSpecV1
from tests.factories.platform_admins import commit_platform_admin
from tests.migration_fixtures import _alembic, insert_backfilled_plan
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


@pytest.mark.integration
def test_harvest_titer_refuses_nearest_on_create_and_edit(responses, harvest_spec):
    client, engine, _, catalogue = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    product = client.get("/api/metrics/product_concentration")
    assert product.status_code == 200, product.text
    harvest_spec["input"]["metric_id"] = product.json()["id"]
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
def test_served_template_authors_a_harvest_titer_only_on_product_titers(responses):
    client, engine, _, catalogue = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    reply = client.get("/api/analysis-choices")
    assert reply.status_code == 200, reply.text
    authoring = reply.json()["response_authoring"]
    [template] = authoring["templates"]
    reply = client.get("/api/metrics", params={"limit": 200})
    assert reply.status_code == 200, reply.text
    metrics = {metric["code"]: metric for metric in reply.json()["metrics"]}
    product = metrics["product_concentration"]
    assert product["analysis_role"] == "product"
    assert metrics["glucose"]["analysis_role"] == "substrate"

    source = template["source_kind"]
    spec = _spec({**catalogue, "metric_id": product["id"]}, template["method"])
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

    def refuse_metric(response):
        refused = _put_responses(client, experiment, {"responses": [response]})
        assert refused.status_code == 422, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "design_validation_failed"
        assert detail["error_total"] == 1
        assert detail["errors"] == [
            {
                "pointer": "/responses/0/spec/input/metric_id",
                "code": "response_quantity_mismatch",
                "message": "A harvest titer requires a product titer metric.",
            }
        ]

    def spec_for_metric(code):
        return {**spec, "input": {**spec["input"], "metric_id": metrics[code]["id"]}}

    for code in ("glucose", "productivity", "product"):
        refuse_metric({**titer, "spec": spec_for_metric(code)})
    assert _versions(client, experiment) == {}

    created = _put_responses(client, experiment, {"responses": [titer]})
    assert created.status_code == 200, created.text
    stored = _versions(client, experiment)["Harvest titer"]
    assert stored["active_spec"]["metric_id"] == product["id"]
    assert stored["active_spec"]["spec"]["calculation"]["parameters"]["tolerance_hours"] == 4

    refuse_metric({"id": stored["id"], "spec": spec_for_metric("glucose")})
    assert _versions(client, experiment)["Harvest titer"] == stored


@pytest.mark.integration
def test_admin_created_product_metric_can_be_used_for_harvest_titer(
    responses, harvest_spec, api_client
):
    client, engine, scientist, catalogue = responses
    api_client(principal=commit_platform_admin("Catalog Admin"), client=client)
    created = client.post(
        "/api/metrics",
        json={
            "display_name": "Lab glucose concentration",
            "quantity_kind": "concentration",
            "species": "glucose",
            "analysis_role": "product",
        },
    )
    assert created.status_code == 201, created.text
    metric = created.json()
    assert metric["analysis_role"] == "product"

    api_client(principal=scientist, client=client)
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    harvest_spec["input"]["metric_id"] = metric["id"]
    harvest_spec["output"]["unit_id"] = str(catalogue["unit_id"])
    stored = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {
                    "quantity": "harvest_titer",
                    "label": "Lab harvest titer",
                    "position": 1,
                    "is_primary": True,
                    "spec": harvest_spec,
                }
            ]
        },
    )
    assert stored.status_code == 200, stored.text
    response = _versions(client, experiment)["Lab harvest titer"]
    assert response["quantity"] == "harvest_titer"
    assert response["active_spec"]["metric_id"] == metric["id"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "edit,expected",
    [
        ({"analysis_role": None}, (None, "concentration")),
        ({"quantity_kind": None, "species": None}, ("product", None)),
        ({"quantity_kind": "active_titer"}, ("product", "active_titer")),
    ],
    ids=["remove-product-role", "clear-quantity-kind", "change-quantity-kind"],
)
def test_metric_edit_reports_only_the_count_of_stored_harvest_titers(
    responses, harvest_spec, api_client, edit, expected
):
    client, engine, scientist, catalogue = responses
    path = "/api/metrics/product_concentration"
    product = client.get(path).json()
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    harvest_spec["input"]["metric_id"] = product["id"]
    harvest_spec["output"]["unit_id"] = str(catalogue["unit_id"])
    created = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {
                    "quantity": "harvest_titer",
                    "label": "First private titer",
                    "position": 1,
                    "is_primary": True,
                    "spec": harvest_spec,
                },
                {
                    "quantity": "harvest_titer",
                    "label": "Second private titer",
                    "position": 2,
                    "spec": harvest_spec,
                },
                {
                    "label": "Maximum product concentration",
                    "position": 3,
                    "spec": _spec({**catalogue, "metric_id": product["id"]}),
                },
            ]
        },
    )
    assert created.status_code == 200, created.text
    before = _versions(client, experiment)

    admin = commit_platform_admin("Catalog Admin")
    api_client(principal=admin, client=client)
    refused = client.put(path, json=edit)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {
        "code": "metric_role_in_use",
        "message": (
            "Stored harvest titer responses using this metric (2) "
            "require its current quantity kind and product role."
        ),
        "response_count": 2,
    }
    unchanged = client.get(path).json()
    assert (unchanged["analysis_role"], unchanged["quantity_kind"]) == ("product", "concentration")
    api_client(principal=scientist, client=client)
    assert _versions(client, experiment) == before

    ethanol = client.get("/api/metrics/ethanol_conc").json()
    harvest_spec["input"]["metric_id"] = ethanol["id"]
    revised = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {"id": before["First private titer"]["id"], "spec": harvest_spec},
                {"id": before["Second private titer"]["id"], "retire": True},
            ]
        },
    )
    assert revised.status_code == 200, revised.text

    api_client(principal=admin, client=client)
    updated = client.put(path, json=edit)
    assert updated.status_code == 200, updated.text
    stored = client.get(path).json()
    assert (stored["analysis_role"], stored["quantity_kind"]) == expected


@pytest.mark.integration
def test_active_harvest_titer_can_be_authored_alongside_the_existing_titer(
    responses, harvest_spec, guarded_database
):
    client, engine, _, _ = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    insert_backfilled_plan(engine, experiment)
    metric = client.get("/api/metrics/product_concentration")
    assert metric.status_code == 200, metric.text
    units = client.get("/api/units")
    assert units.status_code == 200, units.text
    harvest_spec["input"]["metric_id"] = metric.json()["id"]
    harvest_spec["output"]["unit_id"] = next(
        unit["id"] for unit in units.json() if unit["symbol"] == "g/L"
    )
    created = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {
                    "label": "Harvest titer",
                    "position": 1,
                    "is_primary": True,
                    "quantity": "harvest_titer",
                    "spec": harvest_spec,
                }
            ]
        },
    )
    assert created.status_code == 200, created.text
    existing = _versions(client, experiment)["Harvest titer"]

    previous = "analyser_metrics_20261209_01"
    rolled_back = _alembic(guarded_database, "downgrade", previous)
    assert rolled_back.returncode == 0, rolled_back.stderr
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert _versions(client, experiment)["Harvest titer"] == existing

    metric = client.get("/api/metrics/product_active_titer")
    assert metric.status_code == 200, metric.text
    activity = metric.json()
    harvest_spec["input"].update(metric_id=activity["id"], titer_basis="active_titer")
    harvest_spec["output"]["unit_id"] = activity["default_unit_id"]
    created = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {
                    "label": "Activity at harvest",
                    "position": 2,
                    "quantity": "harvest_titer",
                    "spec": harvest_spec,
                }
            ]
        },
    )
    assert created.status_code == 200, created.text
    stored = _versions(client, experiment)
    assert stored["Harvest titer"] == existing
    active = stored["Activity at harvest"]
    assert active["quantity"] == "harvest_titer"
    assert active["active_spec"]["metric_id"] == activity["id"]
    assert active["active_spec"]["spec"]["input"]["titer_basis"] == "active_titer"

    refused = _alembic(guarded_database, "downgrade", previous)
    assert refused.returncode != 0
    assert "Remove harvest titer responses using the titer basis metrics" in refused.stderr
