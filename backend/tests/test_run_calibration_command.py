"""Run calibration commands and their workspace-scoped read route."""

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog, Experiment, MeasurementType, Run, RunCalibration, Workspace
from tests.unit_resolution_support import create_run, ingest_session, keyed

pytestmark = pytest.mark.integration

PATH = "/api/runs/{}/calibrations"


def _metric(code):
    with SessionLocal() as db:
        return db.scalars(select(MeasurementType.id).where(MeasurementType.code == code)).one()


def _put(auth, client, run_id, metric_id, *, factor=0.35, note="  Lab curve  ", key=None):
    return client.put(
        f"{PATH.format(run_id)}/{metric_id}",
        json={"g_per_l_per_unit": factor, "note": note},
        headers=keyed({"Authorization": auth}, key),
    )


def _delete(client, run_id, metric_id, headers):
    return client.delete(f"{PATH.format(run_id)}/{metric_id}", headers=keyed(headers))


def _rows(run_id):
    with SessionLocal() as db:
        return list(db.scalars(select(RunCalibration).where(RunCalibration.run_id == run_id)))


def _audits():
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.target_type == "run_calibration")
                .order_by(AuditLog.id)
            )
        )


def _revision(run_id):
    with SessionLocal() as db:
        return db.get_one(Run, run_id).data_revision


@pytest.fixture
def auth(requires_postgres):
    return ingest_session("scientist")


@pytest.fixture
def run_id(auth):
    return UUID(create_run("Calibration command"))


@pytest.mark.core
def test_declare_stores_one_calibration_and_identical_declarations_preserve_it(
    auth, client, run_id
):
    metric_id = _metric("od_600")
    key = str(uuid4())
    first = _put(auth, client, run_id, metric_id, key=key)
    replay = _put(auth, client, run_id, metric_id, key=key)
    again = _put(auth, client, run_id, metric_id)
    read = client.get(PATH.format(run_id), headers={"Authorization": auth})

    assert (first.status_code, replay.status_code, again.status_code, read.status_code) == (
        200,
        200,
        200,
        200,
    )
    assert first.json()["result"] == {"kind": "run", "id": str(run_id), "data_revision": "1"}
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["receipt_id"] == first.json()["receipt_id"]
    assert again.json()["result"]["data_revision"] == "1"
    assert _revision(run_id) == 1
    (row,) = _rows(run_id)
    assert (row.metric_id, row.g_per_l_per_unit, row.note) == (metric_id, 0.35, "  Lab curve  ")
    (calibration,) = read.json()["calibrations"]
    assert calibration["id"] == str(row.id)
    assert calibration["metric"] == {
        "id": str(metric_id),
        "code": "od_600",
        "name": "Optical density (600nm)",
    }
    assert (calibration["g_per_l_per_unit"], calibration["note"]) == (0.35, "  Lab curve  ")
    assert calibration["actor_name"] == row.actor_name
    assert datetime.fromisoformat(calibration["declared_at"]) == row.declared_at
    audits = _audits()
    assert len(audits) == 1
    assert (audits[0].action, audits[0].target_id, audits[0].receipt_id) == (
        "create",
        str(row.id),
        UUID(first.json()["receipt_id"]),
    )


def test_a_changed_factor_replaces_the_row_and_remove_leaves_no_calibration(auth, client, run_id):
    metric_id = _metric("od_600")
    assert _put(auth, client, run_id, metric_id).status_code == 200
    (first,) = _rows(run_id)

    change = _put(auth, client, run_id, metric_id, factor=0.40)
    assert change.status_code == 200, change.text
    assert change.json()["result"]["data_revision"] == "2"
    assert _revision(run_id) == 2
    (replacement,) = _rows(run_id)
    assert replacement.id != first.id
    assert replacement.g_per_l_per_unit == 0.40
    audits = _audits()
    assert len(audits) == 2
    update = audits[1]
    assert (update.action, update.target_id) == ("update", str(replacement.id))
    assert (update.before_json["id"], update.before_json["g_per_l_per_unit"]) == (
        str(first.id),
        0.35,
    )
    assert (update.after_json["id"], update.after_json["g_per_l_per_unit"]) == (
        str(replacement.id),
        0.40,
    )

    removed = _delete(client, run_id, metric_id, {"Authorization": auth})
    missing = _delete(client, run_id, metric_id, {"Authorization": auth})
    unknown = _delete(client, run_id, uuid4(), {"Authorization": auth})

    assert removed.status_code == 200, removed.text
    assert removed.json()["result"]["data_revision"] == "3"
    assert [(response.status_code, response.json()) for response in (missing, unknown)] == [
        (404, {"detail": {"code": "not_found"}}),
        (404, {"detail": {"code": "not_found"}}),
    ]
    assert _revision(run_id) == 3
    assert _rows(run_id) == []
    assert client.get(PATH.format(run_id), headers={"Authorization": auth}).json() == {
        "calibrations": []
    }
    audits = _audits()
    assert len(audits) == 3
    assert (audits[2].action, audits[2].target_id) == ("delete", str(replacement.id))


@pytest.mark.parametrize(
    ("code", "factor", "note", "field"),
    [
        ("dry_cell_weight", 0.35, "Lab curve", "metric_id"),
        (None, 0.35, "Lab curve", "metric_id"),
        ("od_600", 0, "Lab curve", "g_per_l_per_unit"),
        ("od_600", -0.35, "Lab curve", "g_per_l_per_unit"),
        ("od_600", 0.35, "   ", "note"),
    ],
    ids=["wrong-kind", "unknown-metric", "zero", "negative", "blank-note"],
)
def test_refusal_names_the_field_and_leaves_the_run_unchanged(
    auth, client, run_id, code, factor, note, field
):
    response = _put(
        auth, client, run_id, _metric(code) if code else uuid4(), factor=factor, note=note
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["code"], detail["field"]) == ("calibration_invalid", field)
    assert _rows(run_id) == []
    assert _revision(run_id) == 0
    assert _audits() == []


def test_a_viewer_can_read_but_cannot_declare_or_remove(auth, client, run_id, monkeypatch):
    metric_id = _metric("od_600")
    assert _put(auth, client, run_id, metric_id).status_code == 200
    viewer = ingest_session("viewer")
    headers = {"Authorization": viewer}

    read = client.get(PATH.format(run_id), headers=headers)
    put = client.put(
        f"{PATH.format(run_id)}/{metric_id}",
        headers=keyed(headers),
        json={"g_per_l_per_unit": 0.40, "note": "New measurement"},
    )
    delete = _delete(client, run_id, metric_id, headers)

    assert read.status_code == 200, read.text
    (calibration,) = read.json()["calibrations"]
    assert calibration["g_per_l_per_unit"] == 0.35
    for response in (put, delete):
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "workspace_permission_denied"
    assert _revision(run_id) == 1
    assert len(_rows(run_id)) == 1


def test_another_workspaces_run_is_not_found_on_all_three_routes(auth, client, run_id):
    with SessionLocal() as db, db.begin():
        other = Workspace(id=uuid4(), slug="other-calibration-workspace", name="Other")
        db.add(other)
        db.flush()
        hidden_id = uuid4()
        db.add(Run(id=hidden_id, workspace_id=other.id, name="Hidden", status="completed"))
    metric_id = _metric("od_600")

    responses = [
        client.get(PATH.format(hidden_id), headers={"Authorization": auth}),
        _put(auth, client, hidden_id, metric_id),
        _delete(client, hidden_id, metric_id, {"Authorization": auth}),
    ]

    assert [(response.status_code, response.json()) for response in responses] == [
        (404, {"detail": {"code": "not_found"}})
    ] * 3
    assert _rows(hidden_id) == []
    assert _revision(hidden_id) == 0


def test_each_run_lists_only_its_own_calibrations_in_metric_code_order(auth, client, run_id):
    other_id = UUID(create_run("Other calibration run"))
    metric_id = _metric("od_600")
    with SessionLocal() as db, db.begin():
        run = db.get_one(Run, run_id)
        experiment = Experiment(id=uuid4(), workspace_id=run.workspace_id, name="Shared study")
        extra = MeasurementType(
            id=uuid4(),
            code="od_550",
            name="Optical density (550nm)",
            quantity_kind="optical_density",
            species="biomass",
        )
        db.add_all([experiment, extra])
        db.flush()
        run.experiment_id = experiment.id
        db.get_one(Run, other_id).experiment_id = experiment.id
        extra_id = extra.id

    assert _put(auth, client, run_id, metric_id).status_code == 200
    assert _put(auth, client, run_id, extra_id, factor=0.25).status_code == 200
    assert _put(auth, client, other_id, metric_id, factor=0.40).status_code == 200

    def factors(response):
        assert response.status_code == 200, response.text
        return [
            (row["metric"]["code"], row["g_per_l_per_unit"])
            for row in response.json()["calibrations"]
        ]

    assert factors(client.get(PATH.format(run_id), headers={"Authorization": auth})) == [
        ("od_550", 0.25),
        ("od_600", 0.35),
    ]
    assert factors(client.get(PATH.format(other_id), headers={"Authorization": auth})) == [
        ("od_600", 0.40)
    ]
