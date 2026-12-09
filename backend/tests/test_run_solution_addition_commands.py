"""Stated addition commands through the API and their stored effects."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.db.database import SessionLocal
from app.models.domain import AuditLog, MeasurementType, Run, RunSolutionAddition, Workspace
from app.schemas.run_solutions import AdditionDeclare
from app.services.balance.kernel.balance import species_balance
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.record import ControllerVolume, ReactorRecord, Series
from app.services.balance.run_facts.terms import added_species
from app.services.solution_strengths import Strengths
from app.services.unit_resolution import load_unit_resolver
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest_session,
    keyed,
)

pytestmark = pytest.mark.integration

MEDIUM = {"time_hours": 0, "amount": 1, "unit": "L"}
BOLUS = {"time_hours": 14, "amount": 50, "unit": "mL"}
GLUCOSE = {"kind": "species", "species": "glucose", "value": 500, "unit": "g/L"}
MASS_FRACTION = {**GLUCOSE, "value": 550, "unit": "g/kg"}
DENSITY = {"form": "constant", "g_per_l": 1186.45, "source": "Supplier sheet"}


def _send(auth, client, method, run_id, suffix="", *, body=None, key=None):
    return client.request(
        method,
        f"/api/runs/{run_id}/solutions{suffix}",
        json=body,
        headers=keyed({"Authorization": auth}, key),
    )


def _declare(auth, client, run_id, name, *lines, **fields):
    response = _send(
        auth, client, "POST", run_id, body={"name": name, "lines": list(lines), **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _add(auth, client, run_id, solution_id, body, **options):
    return _send(auth, client, "POST", run_id, f"/{solution_id}/additions", body=body, **options)


def _revision(run_id):
    with SessionLocal() as db:
        return db.scalar(select(Run.data_revision).where(Run.id == run_id))


def _audits():
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.workspace_id == INGEST_WORKSPACE_ID)
                .order_by(AuditLog.id)
            )
        )


@pytest.fixture
def auth(requires_postgres):
    return ingest_session("scientist")


@pytest.fixture
def run_id(auth):
    return UUID(create_run("Addition command"))


@pytest.fixture
def feed_channel(run_id):
    with SessionLocal() as db:
        return str(
            db.scalar(select(MeasurementType.id).where(MeasurementType.code == "feed_delivered"))
        )


def test_adding_a_bolus_moves_the_revision_once(auth, client, run_id):
    solution = _declare(auth, client, run_id, "Feed", GLUCOSE)
    before = len(_audits())
    key = str(uuid4())

    added = _add(auth, client, run_id, solution, BOLUS, key=key)
    replay = _add(auth, client, run_id, solution, BOLUS, key=key)

    assert added.status_code == replay.status_code == 201, added.text
    addition_id = added.json()["result"]["id"]
    assert added.json()["result"] == {
        "kind": "run_solution_addition",
        "id": addition_id,
        "data_revision": "2",
    }
    assert replay.json() == added.json()
    assert replay.headers["Command-Replayed"] == "true"
    assert _revision(run_id) == 2
    (audit,) = _audits()[before:]
    assert (audit.action, audit.target_type, audit.target_id) == (
        "create",
        "run_solution_addition",
        addition_id,
    )
    assert audit.before_json is None
    assert audit.after_json["solution_id"] == solution
    (listed,) = _send(auth, client, "GET", run_id).json()["solutions"][0]["additions"]
    assert (listed["id"], listed["time_hours"], listed["amount"], listed["unit"]) == (
        addition_id,
        14.0,
        50.0,
        "mL",
    )
    assert audit.after_json == {**listed, "solution_id": solution}


def test_stated_kinds_put_initial_charges_in_the_opening_state(auth, client, run_id):
    solution = _declare(auth, client, run_id, "Medium", GLUCOSE)
    for body in (
        MEDIUM,
        {**BOLUS, "time_hours": 2},
        {**BOLUS, "time_hours": 3, "kind": "initial_charge"},
        {**BOLUS, "time_hours": 0, "kind": "addition"},
    ):
        response = _add(auth, client, run_id, solution, body)
        assert response.status_code == 201, response.text

    (listed,) = _send(auth, client, "GET", run_id).json()["solutions"]
    assert [(item["time_hours"], item["kind"]) for item in listed["additions"]] == [
        (0, "initial_charge"),
        (0, "addition"),
        (2, "addition"),
        (3, "initial_charge"),
    ]
    declarations = [
        AdditionDeclare.model_validate(
            {field: row[field] for field in ("time_hours", "amount", "unit", "kind")}
        )
        for row in listed["additions"]
    ]
    holds = listed["holds"]
    strengths = Strengths(holds["per_gram"], holds["per_liter"], None, (), {})
    with SessionLocal() as db:
        resolver = load_unit_resolver(db)
        units = {
            symbol: unit
            for symbol in ("L", "mL")
            if (unit := resolver.resolve(symbol).unit) is not None
        }
        added = added_species({"Medium": declarations}, {"Medium": strengths}, units)
    record = ReactorRecord(
        volume=ControllerVolume(Series([0, 4], [1, 1])),
        concentrations_g_per_l={"glucose": Series([0, 4], [525, 575])},
        charges_g=added.charges_g,
        delivered_g=added.delivered_g,
    )
    result = species_balance(record, "glucose", 0, 4, max_bracket_gap_hours=4)
    assert isinstance(result, SpeciesBalance)
    assert result.start_amount_g == 525
    assert result.delivered_g == pytest.approx(50)
    assert result.net_formation_g == pytest.approx(0, abs=1e-12)


@pytest.mark.parametrize("amount", [0, -50])
def test_an_amount_at_or_below_zero_is_refused(auth, client, run_id, amount):
    solution = _declare(auth, client, run_id, "Feed", GLUCOSE)
    before = len(_audits())

    response = _add(auth, client, run_id, solution, {**BOLUS, "amount": amount})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["field"]) == ("addition_invalid", "amount")
    assert _revision(run_id) == 1
    assert len(_audits()) == before


@pytest.mark.parametrize("unit", ["g/L", "%", "furlong"])
def test_a_unit_that_is_not_a_mass_or_volume_is_refused(auth, client, run_id, unit):
    solution = _declare(auth, client, run_id, "Feed", GLUCOSE)

    response = _add(auth, client, run_id, solution, {**BOLUS, "unit": unit})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["field"]) == ("addition_invalid", "unit")


def test_a_solution_with_a_channel_takes_no_additions(auth, client, run_id, feed_channel):
    solution = _declare(auth, client, run_id, "Feed", MASS_FRACTION, channel_metric_id=feed_channel)

    response = _add(auth, client, run_id, solution, BOLUS)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "solution_has_channel"


def test_a_channel_cannot_be_named_on_a_solution_with_additions(auth, client, run_id, feed_channel):
    solution = _declare(auth, client, run_id, "Batch medium")
    added = _add(auth, client, run_id, solution, MEDIUM)
    assert added.status_code == 201, added.text
    addition = added.json()["result"]["id"]
    replacement = {"name": "Batch medium", "lines": [], "channel_metric_id": feed_channel}

    refused = _send(auth, client, "PUT", run_id, f"/{solution}", body=replacement)

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["field"]) == ("solution_invalid", "channel_metric_id")
    assert (
        _send(auth, client, "DELETE", run_id, f"/{solution}/additions/{addition}").status_code
        == 200
    )
    replaced = _send(auth, client, "PUT", run_id, f"/{solution}", body=replacement)
    assert replaced.status_code == 200, replaced.text


def test_a_volume_addition_of_a_mass_fraction_solution_needs_its_density(auth, client, run_id):
    solution = _declare(auth, client, run_id, "Feed", MASS_FRACTION)

    refused = _add(auth, client, run_id, solution, BOLUS)

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["field"]) == ("addition_invalid", "unit")
    assert "Feed" in detail["message"]
    assert _add(auth, client, run_id, solution, {**BOLUS, "unit": "g"}).status_code == 201
    body = {"name": "Feed", "lines": [MASS_FRACTION], "density": DENSITY}
    assert _send(auth, client, "PUT", run_id, f"/{solution}", body=body).status_code == 200
    assert _add(auth, client, run_id, solution, BOLUS).status_code == 201


def test_a_replace_that_drops_a_needed_density_is_refused(auth, client, run_id):
    solution = _declare(auth, client, run_id, "Feed", MASS_FRACTION, density=DENSITY)
    assert _add(auth, client, run_id, solution, BOLUS).status_code == 201

    response = _send(
        auth, client, "PUT", run_id, f"/{solution}", body={"name": "Feed", "lines": [MASS_FRACTION]}
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["field"]) == ("solution_invalid", "density")
    assert _revision(run_id) == 2


def test_replacing_a_stock_cannot_leave_a_parents_addition_without_density(auth, client, run_id):
    stock = _declare(auth, client, run_id, "Stock")
    parent = _declare(
        auth,
        client,
        run_id,
        "Parent",
        {"kind": "solution", "solution_id": stock, "value": 20, "unit": "mL/L"},
    )
    assert _add(auth, client, run_id, parent, {**BOLUS, "unit": "g"}).status_code == 201

    response = _send(
        auth, client, "PUT", run_id, f"/{stock}", body={"name": "Stock", "lines": [GLUCOSE]}
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["field"]) == ("solution_invalid", "density")
    assert "Parent" in detail["message"]
    assert _revision(run_id) == 3


def test_removing_an_addition_moves_the_revision_once(auth, client, run_id):
    solution = _declare(auth, client, run_id, "Batch medium")
    added = _add(auth, client, run_id, solution, MEDIUM)
    assert added.status_code == 201, added.text
    addition = added.json()["result"]["id"]
    before = len(_audits())
    key = str(uuid4())
    path = f"/{solution}/additions/{addition}"

    removed = _send(auth, client, "DELETE", run_id, path, key=key)
    replay = _send(auth, client, "DELETE", run_id, path, key=key)

    assert removed.status_code == replay.status_code == 200, removed.text
    assert removed.json()["result"] == {
        "kind": "run_solution_addition",
        "id": addition,
        "data_revision": "3",
    }
    assert replay.json() == removed.json()
    assert replay.headers["Command-Replayed"] == "true"
    assert _revision(run_id) == 3
    (audit,) = _audits()[before:]
    assert (audit.action, audit.target_type, audit.target_id) == (
        "delete",
        "run_solution_addition",
        addition,
    )
    assert audit.before_json["solution_id"] == solution
    assert (
        audit.before_json["time_hours"],
        audit.before_json["amount"],
        audit.before_json["unit"],
    ) == (0.0, 1.0, "L")
    assert audit.after_json is None
    assert _send(auth, client, "GET", run_id).json()["solutions"][0]["additions"] == []


def test_removing_a_solution_removes_its_additions(auth, client, run_id):
    solution = _declare(auth, client, run_id, "Batch medium")
    added = _add(auth, client, run_id, solution, MEDIUM)
    assert added.status_code == 201, added.text
    addition = added.json()["result"]["id"]
    before = len(_audits())

    response = _send(auth, client, "DELETE", run_id, f"/{solution}")

    assert response.status_code == 200, response.text
    assert _revision(run_id) == 3
    (audit,) = _audits()[before:]
    assert (audit.action, audit.target_type, audit.target_id) == (
        "delete",
        "run_solution",
        solution,
    )
    (evidence,) = audit.before_json["additions"]
    assert (evidence["id"], evidence["time_hours"], evidence["amount"], evidence["unit"]) == (
        addition,
        0.0,
        1.0,
        "L",
    )
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(RunSolutionAddition)
                .where(RunSolutionAddition.run_id == run_id)
            )
            == 0
        )


def test_a_viewer_cannot_add(requires_postgres, client, monkeypatch):
    auth = ingest_session("viewer")
    run_id = UUID(create_run("Read only"))

    response = _add(auth, client, run_id, uuid4(), MEDIUM)

    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "workspace_permission_denied"
    assert _revision(run_id) == 0


@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_another_workspaces_run_answers_not_found(auth, client, run_id, method):
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(workspace)
        hidden_id = uuid4()
        db.add(
            Run(
                id=hidden_id,
                workspace_id=workspace.id,
                name="Hidden",
                status="completed",
                timezone="UTC",
            )
        )
        db.commit()

    if method == "POST":
        response = _add(auth, client, hidden_id, uuid4(), MEDIUM)
    else:
        response = _send(auth, client, "DELETE", hidden_id, f"/{uuid4()}/additions/{uuid4()}")

    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


@pytest.mark.parametrize("missing", ["solution", "addition"])
def test_a_missing_solution_or_addition_answers_not_found(auth, client, run_id, missing):
    if missing == "solution":
        response = _add(auth, client, run_id, uuid4(), MEDIUM)
    else:
        solution = _declare(auth, client, run_id, "Batch medium")
        response = _send(auth, client, "DELETE", run_id, f"/{solution}/additions/{uuid4()}")

    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})
