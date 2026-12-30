"""Author and prepare balance responses in API tests."""

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Species, SpeciesPart
from app.services.balance.retained import prepare_retained_balance
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile
from tests.response_fixtures import (
    _etag,
    _put_responses,
    _versions,
    claim_response,
    publish_claimed_response,
)
from tests.retained_balance_fixtures import _declare_probe, _online, _probe, _upload
from tests.retained_execution_fixtures import SyntheticAttemptGuard, claimed_reservation
from tests.unit_resolution_support import keyed

ORIGIN = "2026-01-01T00:00:00Z"
DENSITY = {"form": "constant", "g_per_l": 1030, "source": "Pycnometer"}
_ASSAY = "sample_code,sample_time_hours,analyte,value,unit,method,injection\n"
VOLUME = {"Volume": ("vessel_volume", "L")}
CELLS = {"Viable cells": ("viable_cell_density", "cells/mL")}
READINGS = "0,1,500000\n24,1,1000000\n48,1.05,2000000\n72,1.1,3000000\n"
IVCD = {"Imported IVCD": ("ivcd", "10^6 cell day/mL")}
ALIGNED_IVCD = "0,0\n24,0.8\n48,2.3\n72,4.8\n"


def balance_spec(method, **roles):
    return {
        "schema_version": 2,
        "inputs": {
            role: {"metric_id": str(metric), "source_kind": "assay_results"}
            for role, metric in roles.items()
        },
        "calculation": {"method": method, "parameters": {"max_bracket_gap_hours": 1.0}},
    }


def _prepared(lab, spec, plan, *, label="Yield"):
    return _prepare_version(lab, _author_version(lab, spec, label=label), plan)


def _author_version(lab, spec, *, label="Yield"):
    authored = _put_responses(
        lab.client,
        lab.experiment,
        {
            "responses": [
                {"label": label, "position": 1, "is_primary": label == "Yield", "spec": spec}
            ],
        },
    )
    assert authored.status_code == 200, authored.text
    version = _versions(lab.client, lab.experiment)[label]["active_spec"]["id"]
    return UUID(version)


def _prepare_version(lab, version, plan):
    fixture = lab.fixture
    return prepare_retained_balance(
        fixture.engine,
        fixture.actor,
        lab.run,
        version,
        claimed_reservation(fixture.engine, fixture.actor),
        SyntheticAttemptGuard(),
        catalogue_plan=plan,
        storage_root=fixture.root,
    )


@pytest.fixture
def jobs_lab(lab, guarded_database):
    lab.database_url = guarded_database.database_url
    lab.root = f"/api/experiments/{lab.experiment}"
    _review_metrics(lab, ethanol_conc="g/L", dry_cell_weight="g/L")
    return lab


def _review_metrics(lab, **units):
    with Session(lab.fixture.engine) as db, db.begin():
        for code, unit in units.items():
            metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
            metric.default_unit_id = lab.units[unit]
            metric.is_reviewed = True
            lab.metrics[code] = (metric.id, metric.default_unit_id)


def _write(lab, method, path, status, **body):
    reply = lab.client.request(method, lab.url + path, json=body, headers=keyed({}))
    assert reply.status_code == status, reply.text
    return reply.json()["result"]


def _inoculate(lab):
    _write(lab, "POST", "/events", 201, event_type="inoculation", event_ts_utc=ORIGIN)


def _assays(lab, rows, *codes, draw=False, unit="g/L"):
    headers = ["Sample", "Time (h)"]
    roles = [SAMPLE_CODE, HOURS]
    if draw:
        headers.append("Draw")
        roles.append({"role": "sample_volume", "unit": "L"})
    headers.extend(codes)
    roles.extend(analyte(code, unit) for code in codes)
    _upload(
        lab,
        "assays.csv",
        ",".join(headers) + "\n" + rows,
        layout=profile(headers, roles, target="samples", units="none"),
    )


def _define(lab, **specs):
    reply = _put_responses(
        lab.client,
        lab.experiment,
        {
            "responses": [
                {"label": label, "position": index, "is_primary": index == 1, "spec": spec}
                for index, (label, spec) in enumerate(specs.items(), 1)
            ]
        },
    )
    assert reply.status_code == 200, reply.text
    return _versions(lab.client, lab.experiment)


def _refresh(lab, definitions, *runs):
    return lab.client.post(
        lab.root + "/responses/refresh",
        headers=keyed({"If-Match": _etag(lab.client, lab.experiment)}),
        json={
            "run_ids": [str(run) for run in (runs or (lab.run,))],
            "spec_version_ids": [item["active_spec"]["id"] for item in definitions.values()],
        },
    )


def _publish(lab):
    fixture = lab.fixture
    claim = publish_claimed_response(
        fixture.engine,
        claim_response(fixture.engine),
        database_url=lab.database_url,
        storage_root=fixture.root,
    )
    reply = lab.client.get(f"/api/response-jobs/{claim.job_id}")
    assert reply.status_code == 200, reply.text
    job = reply.json()
    assert job["state"] == "succeeded" and job["result"]
    return job


def _compute(lab, definitions, *runs):
    response = _refresh(lab, definitions, *runs)
    assert response.status_code == 202, response.text
    return [_publish(lab) for _ in range(len(definitions) * max(1, len(runs)))]


def _cells(lab, definitions, run=None):
    reply = lab.client.get(lab.root + "/matrix")
    assert reply.status_code == 200, reply.text
    row = next(row for row in reply.json()["rows"] if row["id"] == str(run or lab.run))
    labels = {definition["id"]: label for label, definition in definitions.items()}
    return {labels[cell["response_id"]]: cell for cell in row["cells"]}


def _titer(lab, code):
    metric, unit = lab.metrics[code]
    return {
        "input": {"metric_id": str(metric), "source_kind": "assay_results"},
        "calculation": {"method": "max:v1"},
        "output": {"unit_id": str(unit)},
    }


def _formation(lab, code):
    spec = balance_spec("net_formation:v1", concentration=lab.metrics[code][0])
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    return spec


def _feed(lab, *, species="glucose"):
    result = _write(
        lab,
        "POST",
        "/solutions",
        201,
        name="Feed",
        lines=[{"kind": "species", "species": species, "value": 400, "unit": "g/L"}],
    )
    return result["id"]


def _addition(lab, feed, amount):
    return _write(
        lab, "POST", f"/solutions/{feed}/additions", 201, time_hours=5, amount=amount, unit="L"
    )


def _scale(lab):
    _write(
        lab,
        "PUT",
        "/volume-source",
        200,
        source="weight_over_density",
        metric_id=str(lab.metrics["vessel_weight"][0]),
        broth_mass_tared=True,
        density=DENSITY,
    )


def _formation_spec(lab, *, inoculate=True):
    _upload(
        lab,
        "product.csv",
        "Sample,Time (h),Draw,Lactate\nS0,0,0.1,1\nS10,10,0.1,3\nS20,20,0.1,5\n",
        layout=profile(
            ["Sample", "Time (h)", "Draw", "Lactate"],
            [
                SAMPLE_CODE,
                HOURS,
                {"role": "sample_volume", "unit": "L"},
                analyte("lactate_conc", "g/L"),
            ],
            target="samples",
            units="none",
        ),
    )
    if inoculate:
        _inoculate(lab)
    return _formation(lab, "lactate_conc")


def _yield_spec(lab):
    return balance_spec(
        "yield:v1",
        formed_concentration=lab.metrics["lactate_conc"][0],
        consumed_concentration=lab.metrics["glucose"][0],
    )


def _measured_formation(lab):
    _probe(lab)
    return _formation_spec(lab)


def _scale_formation(lab):
    _online(lab, "scale.csv", "0,2060\n10,2163\n", {"Broth Weight (g)": ("vessel_weight", "g")})
    _scale(lab)
    _assays(lab, "S0,0,1\nS10,10,4\n", "ethanol_conc")
    _inoculate(lab)
    return _formation(lab, "ethanol_conc")


def _amount_growth(lab):
    _probe(lab, readings="0,1.5\n2,1.4\n4,1.3\n6,1.2\n")
    _assays(lab, "S0,0,0.1,0.5\nS2,2,0.1,1\nS4,4,0.1,2\nS6,6,0.1,4\n", "dry_cell_weight", draw=True)
    growth = balance_spec(
        "growth_rate_on_amounts:v1", concentration=lab.metrics["dry_cell_weight"][0]
    )
    growth["calculation"]["parameters"]["max_bracket_gap_hours"] = 2
    return growth


def _cell_consumption(
    lab,
    method,
    substrate,
    *,
    readings=((0, 5), (24, "<0.2"), (48, "<0.1")),
    unit="g/L",
    end_volume=1,
    end_hours=48,
):
    _review_metrics(lab, viable_cell_density="cells/mL", **{substrate: "g/L"})
    _online(
        lab,
        "viable-cells.csv",
        f"0,1,1000000\n24,1,2000000\n{end_hours},{end_volume},4000000\n",
        {"Volume": ("vessel_volume", "L"), "Viable cells": ("viable_cell_density", "cells/mL")},
    )
    _declare_probe(lab)
    rows = "".join(f"S{time},{time},{value}\n" for time, value in readings)
    _assays(lab, rows, substrate, unit=unit)
    spec = balance_spec(
        method, species=lab.metrics[substrate][0], biomass=lab.metrics["viable_cell_density"][0]
    )
    spec["inputs"]["biomass"]["source_kind"] = "measurements"
    spec["calculation"]["parameters"].update(direction="consumption", max_bracket_gap_hours=24)
    return spec


def _integrals_spec(lab):
    _declare_probe(lab)
    spec = balance_spec("viable_cell_integrals:v1", biomass=lab.metrics["viable_cell_density"][0])
    spec["inputs"]["biomass"]["source_kind"] = "measurements"
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 24
    spec["selection"] = {"window": {"kind": "interval", "start_hours": 24, "end_hours": 72}}
    return spec


def _withdraw_alignment(lab, source):
    response = lab.client.delete(f"/api/data-sources/{source}/clock-alignment", headers=keyed({}))
    assert response.status_code == 200, response.text


def _fed_yield(lab):
    _fed_run(lab)
    yield_spec = balance_spec(
        "yield:v1",
        formed_concentration=lab.metrics["ethanol_conc"][0],
        consumed_concentration=lab.metrics["glucose"][0],
    )
    yield_spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    return yield_spec


def _fed_run(lab):
    with Session(lab.fixture.engine) as db, db.begin():
        db.add(
            Species(
                code="feed_sugar", name="Feed sugar", formula="C6H12O6", formula_kind="molecular"
            )
        )
        db.flush()
        db.add(SpeciesPart(species_code="feed_sugar", gives_species="glucose", gives_moles=1))
    _probe(lab, readings="0,2\n10,2.05\n")
    _assays(lab, "S0,0,1,10\nS10,10,6,5\n", "ethanol_conc", "glucose")
    _inoculate(lab)
    _addition(lab, _feed(lab, species="feed_sugar"), 0.05)


def _bounded_yield(lab):
    _upload(
        lab,
        "product.csv",
        _ASSAY + "P0,0,lactate_conc,1,g/L,HPLC,I1\nP10,10,lactate_conc,6,g/L,HPLC,I1\n",
    )
    _upload(
        lab,
        "substrate.csv",
        "Sample,Time (h),Glucose (g/L)\nS0,0,10\nS10,10,<0.1\n",
        layout=profile(
            ["Sample", "Time (h)", "Glucose (g/L)"],
            [SAMPLE_CODE, HOURS, analyte("glucose")],
            target="samples",
        ),
    )
    _probe(lab, readings="0,2\n10,2\n")
    return _yield_spec(lab)
