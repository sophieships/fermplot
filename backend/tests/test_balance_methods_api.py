from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.quantity_kinds import SPECIES_KINDS
from app.models.domain import MeasurementType, Unit
from tests.balance_response_fixtures import balance_spec
from tests.response_fixtures import _experiment_with_runs, _put_responses, _versions
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def _seed_metrics(engine, roles):
    by_role = {role["role"]: role for role in roles}
    preferred_species = {
        "concentration": "ethanol",
        "formed_concentration": "ethanol",
        "consumed_concentration": "glucose",
        "species": "glucose",
    }
    ids = {}
    with Session(engine) as db, db.begin():
        grams = db.scalar(select(Unit.id).where(Unit.symbol == "g"))
        for name, role in by_role.items():
            kind = role["quantity_kind"]
            paired = role.get("same_species_as") or name
            species = by_role[paired].get("species") or preferred_species.get(paired, "biomass")
            ids[name] = uuid4()
            db.add(
                MeasurementType(
                    id=ids[name],
                    code=f"options_{ids[name].hex}",
                    name=f"Options {name}",
                    default_unit_id=grams if kind == "cumulative_net_gas_exchange" else None,
                    quantity_kind=kind,
                    species=species if kind in SPECIES_KINDS else None,
                )
            )
    return ids


def _check_method(client, engine, experiment, options, method, volume):
    name = method["method"]
    family = method["family"]
    roles = list(method["roles"])
    entry = solution = None
    if family == "closure":
        entry = next(role for role in options["entry_roles"] if role["role"] == "concentration")
    if volume is not None:
        roles.extend(volume["roles"])
        if volume["density_role"] is not None:
            roles.append(volume["density_role"])
        solution = {"role": "solution", "quantity_kind": options["solution_quantity_kind"]}

    ids = _seed_metrics(engine, roles + [extra for extra in (entry, solution) if extra])
    required = {role["role"]: ids[role["role"]] for role in roles if role["required"]}
    draft = {"label": name, "position": 1, "is_primary": True}

    def write(inputs, *, density=None, solution_metric=None):
        spec = balance_spec(name, **inputs)
        params = spec["calculation"]["parameters"]
        if family == "specific_rate":
            params["direction"] = "consumption"
        if entry is not None:
            params["element"] = "carbon"
            entry_spec = balance_spec(name, concentration=ids["concentration"])
            spec["species"] = [{"inputs": entry_spec["inputs"]}]
        if volume is not None:
            params["volume_source"] = volume["volume_source"]
            if density is not None:
                params["density"] = density
            if volume["volume_source"] == "weight_over_density":
                params["tare_g"] = 0
            if volume["volume_source"] == "measured":
                params["volume_reading"] = "ungassed_volume"
            if solution_metric is not None:
                solution_spec = balance_spec(name, feed=solution_metric)
                spec["solutions"] = solution_spec["inputs"]
        return _put_responses(client, experiment, {"responses": [dict(draft, spec=spec)]})

    stored = write(required)
    assert stored.status_code == 200, (name, stored.text)
    definition = _versions(client, experiment)[name]
    draft["id"] = definition["id"]
    active = definition["active_spec"]
    assert (active["output_unit_symbol"], active["output_basis"]) == (
        method["unit"],
        method["basis"],
    )

    for role in required:
        missing = write({key: metric for key, metric in required.items() if key != role})
        assert missing.status_code == 422, (name, role, missing.text)
        errors = missing.json()["detail"]["errors"]
        assert {"pointer": "/responses/0/spec", "code": "value_error"} in errors
    for option in roles:
        role = option["role"]
        if option["required"]:
            continue
        inputs = {**required, role: ids[role]}
        added = write(inputs)
        assert added.status_code == 200, (name, role, added.text)
        if option["stands_in_for"] is not None:
            del inputs[option["stands_in_for"]]
            replaced = write(inputs)
            assert replaced.status_code == 200, (name, role, replaced.text)
    if volume is not None:
        with_solution = write(required, solution_metric=ids["solution"])
        assert with_solution.status_code == 200, (name, with_solution.text)
        if density_role := volume["density_role"]:
            inputs = {
                key: metric for key, metric in required.items() if key != density_role["role"]
            }
            declared = write(inputs, density={"constant": 1000, "source": "Pycnometer"})
            assert declared.status_code == 200, (name, declared.text)


@pytest.mark.core
def test_balance_methods_options_author_the_specs_they_describe(responses):
    client, engine, _, _ = responses
    reply = client.get("/api/balance-methods")
    assert reply.status_code == 200, reply.text
    options = reply.json()
    assert options["methods"]
    for method in options["methods"]:
        volumes = method.get("volume_sources", [None])
        assert volumes, method["method"]
        for volume in volumes:
            experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
            _check_method(client, engine, experiment, options, method, volume)
