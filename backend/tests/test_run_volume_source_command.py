"""A run's declared volume source, declared, replaced, removed and read on the real database."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog, MeasurementType, Run, RunVolumeSource, Workspace
from tests.unit_resolution_support import create_run, ingest_session

pytestmark = pytest.mark.integration

PATH = "/api/runs/{}/volume-source"


def _put(auth, client, run_id, body):
    return client.put(
        PATH.format(run_id),
        json=body,
        headers={"Authorization": auth, "Idempotency-Key": f"volume-{uuid4()}"},
    )


def _delete(auth, client, run_id):
    return client.delete(
        PATH.format(run_id),
        headers={"Authorization": auth, "Idempotency-Key": f"volume-{uuid4()}"},
    )


def _metric(code: str) -> str:
    with SessionLocal() as db:
        return str(db.scalar(select(MeasurementType.id).where(MeasurementType.code == code)))


def _density_metric() -> str:
    with SessionLocal() as db:
        metric = MeasurementType(
            code=f"broth_density_{uuid4().hex[:8]}", name="Broth density", quantity_kind="density"
        )
        db.add(metric)
        db.commit()
        return str(metric.id)


def _revision(run_id) -> int | None:
    with SessionLocal() as db:
        return db.scalar(select(Run.data_revision).where(Run.id == run_id))


def _rows(run_id) -> list[RunVolumeSource]:
    with SessionLocal() as db:
        return list(db.scalars(select(RunVolumeSource).where(RunVolumeSource.run_id == run_id)))


def _audits(run_id) -> list[str]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(AuditLog.action)
                .where(
                    AuditLog.target_type == "run_volume_source",
                    AuditLog.target_id == str(run_id),
                )
                .order_by(AuditLog.id)
            )
        )


CONSTANT = {"form": "constant", "g_per_l": 1070.0, "source": "Supplier sheet"}


def _weight_over_density(density: dict | None = CONSTANT, **fields: object) -> dict:
    return {
        "source": "weight_over_density",
        "metric_id": _metric("vessel_weight"),
        "broth_mass_tared": True,
        "density": density,
        **fields,
    }


@pytest.fixture
def auth(requires_postgres):
    return ingest_session("scientist")


@pytest.fixture
def run_id(auth) -> UUID:
    return UUID(create_run("Volume source command"))


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_stale_volume_writes_leave_the_new_declaration_in_place(auth, client, run_id, method):
    original = _weight_over_density()
    if method == "PUT":
        first = _put(auth, client, run_id, original)
        assert first.status_code == 200, first.text
    before = client.get(PATH.format(run_id), headers={"Authorization": auth})
    assert before.status_code == 200, before.text
    revision = before.json()["data_revision"]
    changed = _put(
        auth,
        client,
        run_id,
        {"source": "measured", "metric_id": _metric("vessel_volume"), "reading": "gassed_level"},
    )
    assert changed.status_code == 200, changed.text

    stale = client.request(
        method,
        PATH.format(run_id),
        headers={
            "Authorization": auth,
            "Idempotency-Key": f"volume-{uuid4()}",
            "If-Match": f'"run:{run_id}:{revision}"',
        },
        json=original if method == "PUT" else None,
    )

    assert stale.status_code == 412, stale.text
    assert stale.json()["detail"]["code"] == "precondition_failed"
    read = client.get(PATH.format(run_id), headers={"Authorization": auth}).json()
    assert read["data_revision"] == ("2" if method == "PUT" else "1")
    assert read["volume_source"]["reading"] == "gassed_level"


def test_a_declaration_is_stored_read_back_and_moves_the_revision_once(auth, client, run_id):
    body = _weight_over_density()

    first = _put(auth, client, run_id, body)
    again = _put(auth, client, run_id, body)
    read = client.get(PATH.format(run_id), headers={"Authorization": auth})

    assert first.status_code == 200, first.text
    assert first.json()["result"]["data_revision"] == "1"
    assert again.json()["result"]["data_revision"] == "1"
    (row,) = _rows(run_id)
    assert (row.source, row.broth_mass_tared, row.density_form) == (
        "weight_over_density",
        True,
        "constant",
    )
    assert (row.density_g_per_l, row.density_source) == (1070.0, "Supplier sheet")
    assert _audits(run_id) == ["create"]
    declared = read.json()["volume_source"]
    assert declared["metric"]["code"] == "vessel_weight"
    assert declared["density"] == {
        "form": "constant",
        "g_per_l": 1070.0,
        "source": "Supplier sheet",
    }


def test_a_changed_source_replaces_the_row_and_removing_it_leaves_none(auth, client, run_id):
    _put(auth, client, run_id, _weight_over_density())
    (first,) = _rows(run_id)

    changed = _put(
        auth,
        client,
        run_id,
        {"source": "measured", "metric_id": _metric("vessel_volume"), "reading": "gassed_level"},
    )
    (second,) = _rows(run_id)
    removed = _delete(auth, client, run_id)
    removed_again = _delete(auth, client, run_id)
    read = client.get(PATH.format(run_id), headers={"Authorization": auth})

    assert changed.status_code == 200, changed.text
    assert second.id != first.id
    assert (second.source, second.reading, second.density_form) == (
        "measured",
        "gassed_level",
        None,
    )
    assert removed.json()["result"]["data_revision"] == "3"
    assert removed_again.json()["result"]["data_revision"] == "3"
    assert _rows(run_id) == []
    assert _audits(run_id) == ["create", "update", "delete"]
    assert read.json() == {"run_id": str(run_id), "data_revision": "3", "volume_source": None}


def test_a_density_series_and_a_density_value_are_stored_in_their_forms(auth, client, run_id):
    density_metric = _density_metric()

    series = _put(
        auth, client, run_id, _weight_over_density({"form": "series", "metric_id": density_metric})
    )
    stored_series = _rows(run_id)[0]
    value = _put(
        auth,
        client,
        run_id,
        _weight_over_density(
            {"form": "value", "g_per_l": 1050.0, "start_hours": 0, "end_hours": 0}
        ),
    )
    (stored_value,) = _rows(run_id)

    assert (series.status_code, value.status_code) == (200, 200)
    assert str(stored_series.density_metric_id) == density_metric
    assert stored_series.density_g_per_l is None
    assert (
        stored_value.density_g_per_l,
        stored_value.density_start_hours,
        stored_value.density_end_hours,
    ) == (1050.0, 0.0, 0.0)


@pytest.fixture
def evaporation_metric_id(run_id) -> str:
    with SessionLocal() as db:
        evaporation = MeasurementType(
            code="evaporated_water",
            name="Evaporated water",
            quantity_kind="cumulative_amount_removed",
            species="water",
        )
        db.add(evaporation)
        db.commit()
        return str(evaporation.id)


@pytest.mark.parametrize("source", ["measured", "weight_over_density", "reconstructed"])
@pytest.mark.parametrize("form", ["series", "constant"])
def test_density_and_evaporation_are_read_back(
    auth, client, run_id, evaporation_metric_id, source, form
):
    evaporation = (
        {"form": "series", "metric_id": evaporation_metric_id}
        if form == "series"
        else {"form": "constant", "g_per_h": 1.5, "source": "Condensate trap"}
    )
    if source == "weight_over_density":
        body = _weight_over_density(evaporation=evaporation)
    else:
        body = {
            "source": source,
            "metric_id": _metric("vessel_volume"),
            "evaporation": evaporation,
            "density": CONSTANT,
        }
        if source == "measured":
            body["reading"] = "ungassed_volume"
        else:
            body["gas_and_evaporation"] = "not_counted"

    declared_response = _put(auth, client, run_id, body)
    assert declared_response.status_code == 200, declared_response.text
    assert _put(auth, client, run_id, body).json()["result"]["data_revision"] == "1"
    read = client.get(PATH.format(run_id), headers={"Authorization": auth})
    assert read.status_code == 200, read.text
    declared = read.json()["volume_source"]

    assert declared["source"] == source
    assert declared["gas_and_evaporation"] == body.get("gas_and_evaporation")
    assert declared["evaporation"] == evaporation
    if form == "series":
        assert declared["evaporation_metric"]["code"] == "evaporated_water"
    else:
        assert declared["evaporation_metric"] is None
    assert declared["density"] == CONSTANT


@pytest.mark.parametrize(
    ("body", "field"),
    [
        (lambda: {"source": "measured", "metric_id": _metric("vessel_volume")}, "reading"),
        (lambda: _weight_over_density(None), "density"),
        (lambda: _weight_over_density(broth_mass_tared=False), "broth_mass_tared"),
        (lambda: _weight_over_density({**CONSTANT, "source": "  "}), "density.source"),
        (
            lambda: {
                "source": "measured",
                "metric_id": _metric("vessel_volume"),
                "reading": "ungassed_volume",
                "density": {**CONSTANT, "g_per_l": 0},
            },
            "density.g_per_l",
        ),
        (
            lambda: {
                "source": "reconstructed",
                "metric_id": _metric("vessel_volume"),
                "gas_and_evaporation": "not_counted",
                "density": {"form": "value", "g_per_l": -1, "start_hours": 0, "end_hours": 5},
            },
            "density.g_per_l",
        ),
        (
            lambda: _weight_over_density(
                {"form": "value", "g_per_l": 1050.0, "start_hours": 5, "end_hours": 4}
            ),
            "density.end_hours",
        ),
        (lambda: _weight_over_density(metric_id=_metric("vessel_volume")), "metric_id"),
        (
            lambda: _weight_over_density({"form": "series", "metric_id": _metric("vessel_volume")}),
            "density.metric_id",
        ),
        (lambda: {"source": "controller", "metric_id": str(uuid4())}, "metric_id"),
        (
            lambda: {
                "source": "controller",
                "metric_id": _metric("vessel_volume"),
                "density": CONSTANT,
            },
            "density",
        ),
        (
            lambda: {"source": "reconstructed", "metric_id": _metric("vessel_volume")},
            "gas_and_evaporation",
        ),
        (
            lambda: {
                "source": "measured",
                "metric_id": _metric("vessel_volume"),
                "reading": "ungassed_volume",
                "gas_and_evaporation": "counted",
            },
            "gas_and_evaporation",
        ),
        (
            lambda: {
                "source": "controller",
                "metric_id": _metric("vessel_volume"),
                "evaporation": {"form": "constant", "g_per_h": 1, "source": "Condensate trap"},
            },
            "evaporation",
        ),
    ],
    ids=[
        "measured-without-reading",
        "no-density",
        "not-tared",
        "blank-constant-source",
        "measured-zero-density",
        "reconstructed-negative-density",
        "value-ends-before-start",
        "volume-metric-for-broth-mass",
        "volume-metric-for-density",
        "unknown-metric",
        "controller-with-density",
        "rebuilt-without-accounting-status",
        "measured-with-accounting-status",
        "controller-with-evaporation",
    ],
)
def test_a_refused_declaration_names_its_field_and_changes_nothing(
    auth, client, run_id, body, field
):
    refused = _put(auth, client, run_id, body())

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["field"]) == ("volume_source_invalid", field)
    assert _rows(run_id) == []
    assert _revision(run_id) == 0


def test_a_viewer_reads_but_cannot_declare(requires_postgres, client, monkeypatch):
    auth = ingest_session("viewer")
    run_id = UUID(create_run("Read only"))

    refused = _put(auth, client, run_id, _weight_over_density())
    read = client.get(PATH.format(run_id), headers={"Authorization": auth})

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "workspace_permission_denied"
    assert read.json() == {"run_id": str(run_id), "data_revision": "0", "volume_source": None}
    assert _rows(run_id) == []


def test_a_run_in_another_workspace_is_not_found(auth, client, run_id):
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(other)
        db.flush()
        hidden = Run(workspace_id=other.id, name="hidden", status="completed", timezone="UTC")
        db.add(hidden)
        db.commit()
        hidden_id = hidden.id

    responses = [
        _put(auth, client, hidden_id, _weight_over_density()),
        _delete(auth, client, hidden_id),
        client.get(PATH.format(hidden_id), headers={"Authorization": auth}),
    ]

    assert [(r.status_code, r.json()) for r in responses] == [
        (404, {"detail": {"code": "not_found"}})
    ] * 3
    assert _rows(hidden_id) == []
