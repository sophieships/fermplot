"""Solution commands through the API and the stored rows on PostgreSQL."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog, MeasurementType, Run, Unit, Workspace
from tests.unit_resolution_support import create_run, ingest_session

pytestmark = pytest.mark.integration

PATH = "/api/runs/{}/solutions"
DENSITY = {"form": "constant", "g_per_l": 1186.45, "source": "Supplier sheet"}


def _send(auth, client, method, run_id, solution_id=None, *, body=None, key=None):
    path = PATH.format(run_id)
    if solution_id is not None:
        path += f"/{solution_id}"
    return client.request(
        method,
        path,
        json=body,
        headers={"Authorization": auth, "Idempotency-Key": key or str(uuid4())},
    )


def _species(value=500, unit="g/L", species="glucose", **fields):
    return {"kind": "species", "species": species, "value": value, "unit": unit, **fields}


def _stock(solution_id, dose=20):
    return {"kind": "solution", "solution_id": solution_id, "value": dose, "unit": "mL/L"}


def _declare(auth, client, run_id, name, *lines, **fields):
    response = _send(
        auth, client, "POST", run_id, body={"name": name, "lines": list(lines), **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _assert_invalid(response, field):
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["field"]) == ("solution_invalid", field)
    return detail["message"]


def _revision(run_id):
    with SessionLocal() as db:
        return db.scalar(select(Run.data_revision).where(Run.id == run_id))


def _audits(solution_id):
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.target_type == "run_solution", AuditLog.target_id == solution_id)
                .order_by(AuditLog.id)
            )
        )


@pytest.fixture
def auth(requires_postgres):
    return ingest_session("scientist")


@pytest.fixture
def run_id(auth):
    return UUID(create_run("Solution command"))


@pytest.fixture
def channels(run_id):
    with SessionLocal() as db:
        metrics = {
            code: metric_id
            for code, metric_id in db.execute(
                select(MeasurementType.code, MeasurementType.id).where(
                    MeasurementType.code.in_(
                        ("feed_delivered", "feed_bottle_mass", "vessel_volume")
                    )
                )
            )
        }
        volume = MeasurementType(
            code=f"pumped_volume_{uuid4().hex[:8]}",
            name="Pumped volume",
            quantity_kind="cumulative_volume_delivered",
            default_unit_id=db.scalar(select(Unit.id).where(Unit.symbol == "L")),
        )
        db.add(volume)
        db.flush()
        metrics["volume_delivered"] = volume.id
        db.commit()
    return {code: str(metric_id) for code, metric_id in metrics.items()}


def test_declaring_a_feed_moves_the_revision_once(auth, client, run_id, channels):
    body = {
        "name": "Feed",
        "channel_metric_id": channels["feed_delivered"],
        "lines": [_species(550, "g/kg")],
    }
    key = str(uuid4())
    first = _send(auth, client, "POST", run_id, body=body, key=key)
    replay = _send(auth, client, "POST", run_id, body=body, key=key)

    assert first.status_code == replay.status_code == 201, first.text
    result = first.json()["result"]
    assert result["kind"] == "run_solution"
    assert result["data_revision"] == "1"
    assert replay.json() == first.json()
    assert replay.headers["Command-Replayed"] == "true"
    assert _revision(run_id) == 1
    (audit,) = _audits(result["id"])
    assert audit.action == "create"
    assert audit.before_json is None
    assert audit.after_json["lines"][0]["value"] == 550
    read = _send(auth, client, "GET", run_id)
    (solution,) = read.json()["solutions"]
    assert solution["holds"]["per_gram"] == {"glucose": 0.55}


def test_a_per_volume_feed_on_a_volume_channel_needs_no_density(auth, client, run_id, channels):
    _declare(
        auth, client, run_id, "Feed", _species(), channel_metric_id=channels["volume_delivered"]
    )


@pytest.mark.parametrize(
    ("channel", "value", "unit", "metadata"),
    [
        ("feed_delivered", 500, "g/L", {}),
        ("feed_bottle_mass", 500, "g/L", {"bottle": {"resolution_g": 2, "change_hours": [8, 12]}}),
        ("volume_delivered", 550, "g/kg", {}),
    ],
)
def test_a_mismatched_basis_is_refused_until_a_density_is_given(
    auth, client, run_id, channels, channel, value, unit, metadata
):
    body = {
        "name": "Feed",
        "channel_metric_id": channels[channel],
        "lines": [_species(value, unit)],
        **metadata,
    }
    refused = _send(auth, client, "POST", run_id, body=body)
    assert "Feed" in _assert_invalid(refused, "density")
    assert _revision(run_id) == 0
    accepted = _send(auth, client, "POST", run_id, body={**body, "density": DENSITY})
    assert accepted.status_code == 201, accepted.text


def test_a_bare_percent_is_refused_by_the_command(auth, client, run_id):
    refused = _send(
        auth, client, "POST", run_id, body={"name": "Feed", "lines": [_species(28, "%")]}
    )
    _assert_invalid(refused, "lines[0].unit")


@pytest.mark.parametrize(
    ("channel", "fields", "field", "message"),
    [
        (None, {"lines": [_species(500, "wibble")]}, "lines[0].unit", "wibble"),
        (None, {"lines": [_species(1200, "g/kg")]}, "lines[0].value", "1.2"),
        (
            None,
            {"lines": [_species(60, "% w/w"), _species(50, "% w/w", "ammonia")]},
            "lines",
            "1.1",
        ),
        ("vessel_volume", {}, "channel_metric_id", "vessel_volume"),
        ("feed_bottle_mass", {}, "bottle", "resolution"),
        ("feed_delivered", {"bottle": {"resolution_g": 2}}, "bottle", "bottle-mass"),
        ("feed_bottle_mass", {"bottle": {"resolution_g": 0}}, "bottle.resolution_g", "positive"),
        (
            "feed_bottle_mass",
            {"bottle": {"resolution_g": 2, "change_hours": [8, 4]}},
            "bottle.change_hours",
            "increase",
        ),
        (None, {"lines": [_species(10, "mM", "amino_acids")]}, "lines[0].unit", "formula"),
        (
            None,
            {"lines": [_species(10, "g/L", "unknown_species")]},
            "lines[0].species",
            "unknown_species",
        ),
        (None, {"lines": [_species(10, "% v/v")]}, "lines[0].density", "glucose"),
        (None, {"density": {**DENSITY, "g_per_l": 0}}, "density.g_per_l", "positive"),
        (None, {"density": {**DENSITY, "source": "  "}}, "density.source", "source"),
        (
            None,
            {"lines": [_species(density={**DENSITY, "g_per_l": 0})]},
            "lines[0].density.g_per_l",
            "positive",
        ),
        (
            None,
            {"lines": [_species(density={**DENSITY, "source": "  "})]},
            "lines[0].density.source",
            "source",
        ),
    ],
    ids=[
        "unknown-unit",
        "fraction",
        "fractions",
        "wrong-channel",
        "missing-bottle",
        "wrong-bottle",
        "resolution",
        "change-hours",
        "no-formula",
        "unknown-species",
        "ingredient-density-missing",
        "density",
        "density-source",
        "ingredient-density",
        "ingredient-density-source",
    ],
)
def test_refusals(auth, client, run_id, channels, channel, fields, field, message):
    body = {"name": "Feed", "lines": [], "channel_metric_id": channels.get(channel), **fields}
    refused = _send(auth, client, "POST", run_id, body=body)
    assert message in _assert_invalid(refused, field)
    assert _revision(run_id) == 0


def test_a_name_is_unique_on_the_run_ignoring_case(auth, client, run_id):
    _declare(auth, client, run_id, "Feed")
    refused = _send(auth, client, "POST", run_id, body={"name": "feed", "lines": []})
    _assert_invalid(refused, "name")


def test_a_stock_from_another_run_is_refused(auth, client, run_id):
    other = create_run("Stock run")
    stock = _declare(auth, client, other, "Stock")
    refused = _send(auth, client, "POST", run_id, body={"name": "Feed", "lines": [_stock(stock)]})
    assert stock in _assert_invalid(refused, "lines[0].solution_id")


def test_conflicting_used_by_cells_answers_are_refused_across_the_run(auth, client, run_id):
    _declare(auth, client, run_id, "Stock", _species(used_by_cells="yes"))
    refused = _send(
        auth,
        client,
        "POST",
        run_id,
        body={
            "name": "Feed",
            "lines": [_species(used_by_cells="no")],
        },
    )
    assert "glucose" in _assert_invalid(refused, "lines[0].used_by_cells")
    assert _revision(run_id) == 1


def test_a_replace_that_closes_a_cycle_is_refused(auth, client, run_id):
    stock = _declare(auth, client, run_id, "Stock")
    feed = _declare(auth, client, run_id, "Feed", _species(), _stock(stock))
    refused = _send(
        auth, client, "PUT", run_id, stock, body={"name": "Stock", "lines": [_stock(feed)]}
    )
    assert "Stock → Feed → Stock" in _assert_invalid(refused, "lines[0].solution_id")
    assert _revision(run_id) == 2
    assert len(_audits(stock)) == 1


def test_replace_rechecks_a_dependent_solutions_density(auth, client, run_id, channels):
    stock = _declare(auth, client, run_id, "Stock")
    _declare(
        auth, client, run_id, "Feed", _stock(stock), channel_metric_id=channels["feed_delivered"]
    )
    refused = _send(
        auth, client, "PUT", run_id, stock, body={"name": "Stock", "lines": [_species()]}
    )
    assert "Feed" in _assert_invalid(refused, "density")
    assert _revision(run_id) == 2
    assert len(_audits(stock)) == 1


def test_replace_keeps_the_id_and_moves_the_revision_once(auth, client, run_id):
    stock = _declare(auth, client, run_id, "Stock", _species(200))
    _declare(auth, client, run_id, "Medium", _stock(stock))
    changed = _send(
        auth, client, "PUT", run_id, stock, body={"name": "Stock", "lines": [_species(300)]}
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["result"] == {"kind": "run_solution", "id": stock, "data_revision": "3"}
    assert _revision(run_id) == 3
    created, updated = _audits(stock)
    assert (created.action, updated.action) == ("create", "update")
    assert updated.before_json["lines"][0]["value"] == 200
    assert updated.after_json["lines"][0]["value"] == 300
    medium, _ = _send(auth, client, "GET", run_id).json()["solutions"]
    assert medium["holds"]["per_liter"] == {"glucose": 6}


def test_replacing_with_the_same_composition_is_a_no_op(auth, client, run_id):
    stock = _declare(auth, client, run_id, "Stock", _species(200))
    unchanged = _send(
        auth, client, "PUT", run_id, stock, body={"name": "Stock", "lines": [_species(200)]}
    )

    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["result"]["data_revision"] == "1"
    assert _revision(run_id) == 1
    (audit,) = _audits(stock)
    assert audit.action == "create"


def test_a_stock_another_solution_names_cannot_be_removed(auth, client, run_id):
    stock = _declare(auth, client, run_id, "Stock", _species(200))
    medium = _declare(auth, client, run_id, "Medium", _stock(stock))
    refused = _send(auth, client, "DELETE", run_id, stock)

    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["named_by"]) == ("solution_in_use", ["Medium"])
    assert _revision(run_id) == 2
    assert len(_audits(stock)) == 1
    assert _send(auth, client, "DELETE", run_id, medium).status_code == 200
    removed = _send(auth, client, "DELETE", run_id, stock)
    assert removed.status_code == 200, removed.text
    assert removed.json()["result"] == {"kind": "run_solution", "id": stock, "data_revision": "4"}
    assert _revision(run_id) == 4
    created, deleted = _audits(stock)
    assert (created.action, deleted.action) == ("create", "delete")
    assert deleted.before_json["lines"][0]["value"] == 200
    assert deleted.after_json is None
    assert _send(auth, client, "GET", run_id).json()["solutions"] == []


def test_a_change_to_one_runs_solution_leaves_another_run_alone(auth, client, run_id):
    other = UUID(create_run("Independent run"))
    _declare(auth, client, other, "Feed")
    _declare(auth, client, run_id, "Feed")
    assert _revision(other) == 1


def test_a_viewer_cannot_declare(requires_postgres, client, monkeypatch):
    auth = ingest_session("viewer")
    run_id = UUID(create_run("Read only"))
    refused = _send(auth, client, "POST", run_id, body={"name": "Feed", "lines": []})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "workspace_permission_denied"
    assert _revision(run_id) == 0


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_another_workspaces_run_answers_not_found(auth, client, run_id, method):
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(other)
        db.flush()
        hidden = Run(workspace_id=other.id, name="Hidden", status="completed", timezone="UTC")
        db.add(hidden)
        db.commit()
        hidden_id = hidden.id
    response = _send(
        auth,
        client,
        method,
        hidden_id,
        None if method == "POST" else uuid4(),
        body=None if method == "DELETE" else {"name": "Feed", "lines": []},
    )
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_a_missing_solution_answers_not_found(auth, client, run_id, method):
    response = _send(
        auth,
        client,
        method,
        run_id,
        uuid4(),
        body=None if method == "DELETE" else {"name": "Feed", "lines": []},
    )
    assert (response.status_code, response.json()) == (404, {"detail": {"code": "not_found"}})
