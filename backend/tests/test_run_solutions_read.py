"""Read stored run recipes as a workspace viewer, with a build outcome per solution."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    MeasurementType,
    Run,
    RunSolution,
    RunSolutionAddition,
    RunSolutionLine,
    Species,
    Unit,
    Workspace,
)
from tests.unit_resolution_support import create_run, ingest_session

pytestmark = pytest.mark.integration


@pytest.fixture
def auth(requires_postgres):
    return ingest_session("viewer")


@pytest.fixture
def run_id(auth):
    return UUID(create_run("Run solutions"))


def _get(auth, client, run_id):
    return client.get(f"/api/runs/{run_id}/solutions", headers={"Authorization": auth})


def _solution(db, run, name, **fields):
    row = RunSolution(
        run_id=run.id,
        workspace_id=run.workspace_id,
        name=name,
        principal_id=uuid4(),
        actor_name="Lab technician",
        declared_at=datetime(2026, 1, 1, tzinfo=UTC),
        **fields,
    )
    db.add(row)
    db.flush()
    return row


def _line(db, solution, *, value, symbol, position=0, **fields):
    unit = db.scalars(select(Unit).where(Unit.symbol == symbol)).one()
    db.add(
        RunSolutionLine(
            id=uuid4(),
            solution_id=solution.id,
            run_id=solution.run_id,
            position=position,
            value=value,
            unit_id=unit.id,
            **fields,
        )
    )


def test_a_run_without_solutions_lists_none(auth, client, run_id):
    response = _get(auth, client, run_id)

    assert (response.status_code, response.json()) == (
        200,
        {"run_id": str(run_id), "solutions": []},
    )


def test_the_read_shows_what_a_medium_holds(auth, client, run_id):
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        channel = db.scalars(
            select(MeasurementType).where(MeasurementType.code == "feed_delivered")
        ).one()
        stock = _solution(db, run, "Stock")
        unknown = _solution(db, run, "Unknown stock")
        medium = _solution(
            db,
            run,
            "Medium",
            channel_metric_id=channel.id,
            lot="A-1",
            density_g_per_l=1050.0,
            density_source="Lab record",
            resolution_g=2.0,
            bottle_change_hours=[3.0, 5.0],
        )
        _line(db, stock, value=200.0, symbol="g/L", species_code="glucose", used_by_cells="yes")
        _line(db, medium, value=2.0, symbol="mL/L", nested_solution_id=unknown.id, position=1)
        _line(db, medium, value=20.0, symbol="mL/L", nested_solution_id=stock.id)
        medium_id, stock_id, unknown_id = medium.id, stock.id, unknown.id
        db.commit()

    response = _get(auth, client, run_id)

    assert response.status_code == 200, response.text
    medium, stock, unknown = response.json()["solutions"]
    assert [medium["id"], stock["id"], unknown["id"]] == [
        str(medium_id),
        str(stock_id),
        str(unknown_id),
    ]
    assert medium["holds"] == {
        "per_gram": {},
        "per_liter": {"glucose": 4.0},
        "without_recipe": ["Unknown stock"],
    }
    assert medium["not_built"] is None
    assert medium["channel"]["code"] == "feed_delivered"
    assert medium["additions"] == []
    assert medium["declaration"]["lot"] == "A-1"
    assert medium["declaration"]["density"] == {
        "form": "constant",
        "g_per_l": 1050.0,
        "source": "Lab record",
    }
    assert medium["declaration"]["bottle"] == {"resolution_g": 2.0, "change_hours": [3.0, 5.0]}
    assert medium["declaration"]["lines"] == [
        {"kind": "solution", "solution_id": str(stock_id), "value": 20.0, "unit": "mL/L"},
        {"kind": "solution", "solution_id": str(unknown_id), "value": 2.0, "unit": "mL/L"},
    ]
    assert stock["declaration"]["lines"][0]["used_by_cells"] == "yes"
    assert medium["actor_name"] == "Lab technician"
    assert medium["declared_at"] == "2026-01-01T00:00:00Z"


def test_the_read_lists_a_solutions_additions_in_time_order(auth, client, run_id):
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        medium = _solution(db, run, "Batch medium")
        _line(db, medium, value=10.0, symbol="g/L", species_code="glucose")
        _line(db, medium, value=5.0, symbol="g/L", species_code="ethanol", position=1)
        units = {
            unit.symbol: unit.id
            for unit in db.scalars(select(Unit).where(Unit.symbol.in_(("L", "mL"))))
        }
        for hour, amount, symbol, day in [(14, 50, "mL", 3), (0, 1, "L", 1), (14, 75, "mL", 2)]:
            db.add(
                RunSolutionAddition(
                    id=uuid4(),
                    solution_id=medium.id,
                    run_id=run_id,
                    time_hours=hour,
                    kind="initial_charge" if hour == 0 else "addition",
                    amount=amount,
                    unit_id=units[symbol],
                    principal_id=uuid4(),
                    actor_name="Lab technician",
                    declared_at=datetime(2026, 1, day, tzinfo=UTC),
                )
            )
        db.commit()

    response = _get(auth, client, run_id)

    assert response.status_code == 200, response.text
    (medium,) = response.json()["solutions"]
    assert medium["holds"]["per_liter"] == {"glucose": 10.0, "ethanol": 5.0}
    assert [
        (
            row["time_hours"],
            row["kind"],
            row["amount"],
            row["unit"],
            row["actor_name"],
            row["declared_at"],
        )
        for row in medium["additions"]
    ] == [
        (0.0, "initial_charge", 1.0, "L", "Lab technician", "2026-01-01T00:00:00Z"),
        (14.0, "addition", 75.0, "mL", "Lab technician", "2026-01-02T00:00:00Z"),
        (14.0, "addition", 50.0, "mL", "Lab technician", "2026-01-03T00:00:00Z"),
    ]


@pytest.mark.parametrize(
    ("species", "formula", "code", "message"),
    [
        ("glucose", None, "solution_molarity_without_formula", "has no formula"),
        ("glucose", "Zz", "species_formula_invalid", "Zz"),
        ("d_glucose_monohydrate", None, "solution_species_numbers_invalid", "part glucose"),
    ],
)
def test_a_solution_that_no_longer_builds_says_why(
    auth, client, run_id, species, formula, code, message
):
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        solution = _solution(db, run, "Feed")
        _line(db, solution, value=1.0, symbol="mM", species_code=species)
        independent = _solution(db, run, "Independent")
        _line(db, independent, value=2.0, symbol="g/L", species_code="ethanol")
        glucose = db.get_one(Species, "glucose")
        glucose.formula = formula
        if formula is None:
            glucose.formula_kind = None
        db.commit()

    response = _get(auth, client, run_id)

    assert response.status_code == 200, response.text
    broken, independent = response.json()["solutions"]
    assert broken["declaration"]["name"] == "Feed"
    assert broken["holds"] is None
    assert broken["not_built"]["code"] == code
    assert message in broken["not_built"]["message"]
    assert independent["holds"]["per_liter"] == {"ethanol": 2.0}
    assert independent["not_built"] is None


def test_another_workspaces_run_is_not_found(auth, client, run_id):
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(other)
        db.flush()
        hidden = Run(workspace_id=other.id, name="hidden", status="completed", timezone="UTC")
        db.add(hidden)
        db.flush()
        _solution(db, hidden, "Hidden stock")
        hidden_id = hidden.id
        db.commit()

    response = _get(auth, client, hidden_id)

    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})
