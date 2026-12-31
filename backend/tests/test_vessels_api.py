"""Vessel commands, workspace lineage and scale descriptors through the run read."""

from uuid import UUID, uuid4

import pytest
from psycopg.errors import ForeignKeyViolation
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import AuditLog, MeasurementChannel, MeasurementType, Workspace
from app.services import measurement_channels, run_scale_descriptors
from tests.curation_fixtures import _point
from tests.factories.users import commit_membership
from tests.test_point_override_writes import Curation
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    adopt_default_units,
    create_run,
    ingest,
    ingest_session,
    keyed,
    session_user,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env

pytestmark = pytest.mark.integration

VESSEL = {
    "name": "Bench vessel",
    "total_volume_l": 3,
    "tank_diameter_m": 0.13,
    "impeller_type": "rushton_turbine",
    "impeller_count": 1,
    "impeller_diameter_m": 0.06,
    "power_number": 5.0,
    "power_number_origin": "vendor_sheet",
    "power_number_reference": "Vendor sheet, p. 2",
    "baffle_count": 4,
    "sparger_type": "ring",
}


def _create(client, headers, **overrides):
    response = client.post("/api/vessels", json={**VESSEL, **overrides}, headers=keyed(headers))
    assert response.status_code == 201, response.text
    return response


def _set(client, headers, run, vessel):
    return client.put(f"/api/runs/{run}/vessel", json={"vessel_id": vessel}, headers=headers)


def _read(client, headers, run):
    response = client.get(f"/api/runs/{run}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["scale_descriptors"]


@pytest.fixture
def headers(gas_flow_ingest_env):
    return {"Authorization": gas_flow_ingest_env, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)}


def _configure_channels():
    adopt_default_units(
        {
            "agitation": "RPM",
            "vessel_volume": "L",
            "temperature": "C",
            "broth_viscosity": "cP",
            "broth_density": "g/L",
        }
    )


def _declare_run(
    client,
    headers,
    vessel,
    *,
    rpm,
    liters,
    label="Bench run",
    with_broth=False,
    temperature=0,
    flow_unit="NL/min 0°C 1 atm",
    flow=2,
):
    run = create_run(label)
    columns = f"Time (h),Agitation (RPM),Air Flow [{flow_unit}],Vessel Volume (L)"
    row = f"{rpm},{flow},{liters}"
    first, last = f"0,{row}", f"1,{row}"
    if temperature is not None:
        columns += ",Temperature (C)"
        first += ",20"
        last += f",{temperature}"
    broth = ""
    density = None
    if with_broth:
        columns += ",Broth Viscosity (cP),Broth Density (g/L)"
        broth = ",3,1050"
        density = {"form": "constant", "g_per_l": 1100, "source": "Measured density"}
    detail = ingest(
        client,
        headers["Authorization"],
        "scale.csv",
        f"{columns}\n{first}{broth}\n{last}{broth}\n",
        run,
    )
    assert detail["status"] == "completed", detail
    with SessionLocal() as db:
        metric = db.scalar(
            select(MeasurementType.id).where(MeasurementType.code == "vessel_volume")
        )
    declaration = client.put(
        f"/api/runs/{run}/volume-source",
        json={
            "source": "measured",
            "reading": "ungassed_volume",
            "metric_id": str(metric),
            "density": density,
        },
        headers=keyed(headers),
    )
    assert declaration.status_code == 200, declaration.text
    response = _set(client, headers, run, vessel)
    assert response.status_code == 200, response.text
    return run


@pytest.mark.reference
def test_vessel_reference_and_oldshue_ratios_through_run_detail(client, headers):
    _configure_channels()
    small = _create(client, headers).json()["result"]["id"]
    large = _create(
        client,
        headers,
        name="Pilot vessel",
        total_volume_l=375,
        impeller_diameter_m=0.30,
        tank_diameter_m=0.65,
    ).json()["result"]["id"]
    bench = _declare_run(client, headers, small, rpm=800, liters=2)
    equal_pv = _declare_run(
        client, headers, large, rpm=273.5961514683, liters=250, label="Equal P/V"
    )
    equal_tip = _declare_run(
        client, headers, large, rpm=160, liters=250, label="Equal tip speed", with_broth=True
    )

    base = _read(client, headers, bench)
    for name, expected, abs_tol in (
        ("power", 9.2160, 0.00005),
        ("power_per_volume", 4608, 0.01),
        ("tip_speed", 2.5133, 0.00005),
        ("reynolds_number", 48_000, 0.01),
        ("vvm", 1, 0.00005),
        ("superficial_gas_velocity", 0.0025, 0.00005),
    ):
        assert base[name]["value"] == pytest.approx(expected, abs=abs_tol), base[name]
        assert base[name]["reason"] is None
    assert base["power"]["inputs"]["density"]["source"] == "water_default"
    assert base["power"]["inputs"]["power_number"]["reference"] == "Vendor sheet, p. 2"
    assert base["vvm"]["inputs"]["flow"]["reference"] == "NL/min 0°C 1 atm"
    assert base["vvm"]["inputs"]["volume"]["time_hours"] == 1
    assert base["vvm"]["inputs"]["volume"]["value"] == 2
    assert base["reynolds_number"]["inputs"]["viscosity"]["value"] == 0.001

    pv = _read(client, headers, equal_pv)
    assert pv["power_per_volume"]["value"] == pytest.approx(4608)
    assert pv["power"]["inputs"]["rpm"]["value"] / 800 == pytest.approx(0.3420, abs=0.00005)
    assert pv["tip_speed"]["value"] / base["tip_speed"]["value"] == pytest.approx(
        1.7100, abs=0.00005
    )
    assert pv["reynolds_number"]["value"] / base["reynolds_number"]["value"] == pytest.approx(
        8.5499, abs=0.00005
    )
    tip = _read(client, headers, equal_tip)
    assert tip["reynolds_number"]["value"] == pytest.approx(240_000)
    assert tip["reynolds_number"]["inputs"]["viscosity"]["source"] == "water_default"
    assert tip["reynolds_number"]["inputs"]["density"]["value"] == 1000
    assert tip["tip_speed"]["value"] == pytest.approx(base["tip_speed"]["value"])
    assert tip["tip_speed"]["inputs"]["rpm"]["value"] / 800 == pytest.approx(0.2000)
    assert tip["power_per_volume"]["value"] / base["power_per_volume"]["value"] == pytest.approx(
        0.2000
    )


def test_gas_velocity_uses_temperature_at_airflow_time(client, headers):
    _configure_channels()
    vessel = _create(client, headers).json()["result"]["id"]
    normal, standard = "NL/min 0°C 1 atm", "SL/h 20°C 100 kPa"
    offset_clock = "0.05,20\n0.95,35\n1.05,39\n"
    for flow_unit, flow, temperature, temperature_log, expected in (
        (normal, 2, 37, None, 0.002851495824),
        (standard, 120, 37, None, 0.002622209786),
        (normal, 2, "", None, None),
        (normal, 2, None, offset_clock, 0.002851495824),
    ):
        run = _declare_run(
            client,
            headers,
            vessel,
            rpm=800,
            liters=2,
            label=f"{flow_unit}, temperature {temperature!r}",
            flow_unit=flow_unit,
            flow=flow,
            temperature=temperature,
        )
        if temperature_log is not None:
            detail = ingest(
                client,
                headers["Authorization"],
                "temperature.csv",
                f"Time (h),Temperature (C)\n{temperature_log}",
                run,
            )
            assert detail["status"] == "completed", detail
        descriptors = _read(client, headers, run)
        assert descriptors["vvm"]["value"] == pytest.approx(1)
        assert descriptors["vvm"]["inputs"]["flow"]["reference"] == flow_unit

        velocity = descriptors["superficial_gas_velocity"]
        if expected is None:
            assert (velocity["value"], velocity["reason"]) == (None, "no_temperature_channel")
            continue
        assert velocity["value"] == pytest.approx(expected, abs=1e-12), velocity
        assert velocity["reason"] is None
        inputs = velocity["inputs"]
        assert inputs["flow"]["reference"] == flow_unit
        assert inputs["temperature"]["value"] == pytest.approx(310.15)
        assert inputs["temperature"]["time_hours"] == 1
        assert inputs["pressure"]["value"] == 101_325
        assert inputs["pressure"]["source"] == "assumed_atmospheric_pressure"


def test_scoped_crud_assignment_and_revision(client, headers):
    run = create_run("Vessel assignment")
    creation_headers = keyed(headers)
    created = client.post("/api/vessels", json=VESSEL, headers=creation_headers)
    assert created.status_code == 201, created.text
    replay = client.post("/api/vessels", json=VESSEL, headers=creation_headers)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == created.json()
    vessel_id = created.json()["result"]["id"]
    vessel = f"/api/vessels/{vessel_id}"

    missing = _read(client, headers, run)
    assert {entry["reason"] for entry in missing.values()} == {"no_vessel"}
    assigned = _set(client, headers, run, vessel_id)
    assert assigned.json()["result"]["data_revision"] == "1"
    assert _set(client, headers, run, vessel_id).json()["result"]["data_revision"] == "1"
    detail = client.get(f"/api/runs/{run}", headers=headers)
    assert detail.json()["vessel_id"] == vessel_id
    reasons = detail.json()["scale_descriptors"]
    assert reasons["power"]["reason"] == reasons["tip_speed"]["reason"] == "no_agitation_channel"
    assert reasons["vvm"]["reason"] == "no_gas_flow_channel"

    get = client.get(vessel, headers=headers)
    assert get.json()["name"] == "Bench vessel"
    assert get.headers["ETag"] == created.headers["ETag"]
    assert client.put(vessel, json=VESSEL, headers=headers).status_code == 428
    assert client.delete(vessel, headers={**headers, "If-Match": get.headers["ETag"]}).json() == {
        "detail": {"code": "vessel_in_use"},
    }
    modified = client.put(
        vessel,
        json={**VESSEL, "name": "Renamed", "max_agitation_rpm": 1000},
        headers={**headers, "If-Match": get.headers["ETag"]},
    )
    assert modified.status_code == 200, modified.text
    assert modified.json()["result"]["record_revision"] == "2"
    stale = client.put(vessel, json=VESSEL, headers={**headers, "If-Match": get.headers["ETag"]})
    assert stale.status_code == 412
    revision = client.get(
        f"/api/runs/{run}",
        headers={**headers, "If-None-Match": detail.headers["ETag"]},
    )
    assert revision.status_code == 200
    assert revision.json()["data_revision"] == "2"
    assert _set(client, headers, run, None).json()["result"]["data_revision"] == "3"

    deleted = client.delete(vessel, headers={**headers, "If-Match": modified.headers["ETag"]})
    assert deleted.status_code == 200
    assert client.get(vessel, headers=headers).status_code == 404
    with SessionLocal() as db:
        audit = db.scalars(
            select(AuditLog).where(AuditLog.target_type == "vessel").order_by(AuditLog.id)
        ).all()
        assert [(entry.action, str(entry.receipt_id)) for entry in audit] == [
            (reply, response.json()["receipt_id"])
            for reply, response in (("create", created), ("update", modified), ("delete", deleted))
        ]


def test_vessel_list_and_assignment_respect_the_selected_workspace(client, headers):
    auth = headers["Authorization"]
    foreign_id = uuid4()
    with SessionLocal() as db:
        db.add(Workspace(id=foreign_id, slug="second-vessel-lab", name="Other lab"))
        db.commit()
    commit_membership(session_user(auth), foreign_id, "scientist")
    other = {**headers, "X-Workspace-ID": str(foreign_id)}
    foreign = _create(client, other).json()["result"]["id"]
    first = _create(client, headers).json()["result"]["id"]
    second = _create(client, headers, name="Second").json()["result"]["id"]
    page = client.get("/api/vessels?limit=1", headers=headers).json()
    assert [item["id"] for item in page["items"]] == [second]
    rest = client.get("/api/vessels", params={"cursor": page["next_cursor"]}, headers=headers)
    assert [(item["id"], item["name"]) for item in rest.json()["items"]] == [
        (first, "Bench vessel")
    ]
    assert rest.json()["next_cursor"] is None
    invalid = client.get("/api/vessels", params={"cursor": page["next_cursor"]}, headers=other)
    assert invalid.json() == {"detail": {"code": "invalid_cursor"}}
    assert client.get(f"/api/vessels/{foreign}", headers=headers).json() == {
        "detail": {"code": "not_found"},
    }
    refused_owner = client.post(
        "/api/vessels", headers=keyed(headers), json={**VESSEL, "workspace_id": str(foreign_id)}
    )
    assert refused_owner.status_code == 422
    run = create_run("Scoped assignment")
    hidden = client.get(f"/api/runs/{run}/scale", headers=other)
    assert hidden.status_code == 404 and hidden.json() == {"detail": {"code": "not_found"}}
    assert _set(client, headers, run, foreign).json() == {"detail": {"code": "not_found"}}
    with SessionLocal() as db, pytest.raises(IntegrityError) as failure:
        db.execute(
            text("UPDATE runs SET vessel_id = :vessel WHERE id = :run"),
            {"vessel": UUID(foreign), "run": UUID(run)},
        )
    cause = failure.value.orig
    assert isinstance(cause, ForeignKeyViolation)
    assert cause.diag.constraint_name == "runs_vessel_id_fkey"


def test_scale_reads_synchronized_endpoints_then_applies_point_edits(client, headers, monkeypatch):
    _configure_channels()
    vessel = _create(client, headers).json()["result"]["id"]
    run = _declare_run(client, headers, vessel, rpm=800, liters=2)
    with SessionLocal() as db:
        source_id = db.scalars(
            select(MeasurementChannel.data_source_id)
            .where(MeasurementChannel.run_id == UUID(run))
            .distinct()
        ).one()
    fetched = set()
    read = run_scale_descriptors.read_channel_series

    def observe(*args, **kwargs):
        result = read(*args, **kwargs)
        fetched.update(series.identity.variable_name for series in result.series)
        return result

    monkeypatch.setattr(run_scale_descriptors, "read_channel_series", observe)
    before = _read(client, headers, run)
    assert before["power"]["inputs"]["rpm"]["time_hours"] == 1
    assert before["vvm"]["value"] == pytest.approx(1)
    assert not fetched
    edits = Curation(client, monkeypatch)
    edits.edit(_point(source_id, "Agitation (RPM)", 0), 600)
    mark = edits.mark("mark-invalid", _point(source_id, "Agitation (RPM)", 1))
    after = _read(client, headers, run)
    assert after["power"]["inputs"]["rpm"]["value"] == 600
    assert after["power_per_volume"]["inputs"]["volume"]["time_hours"] == 0
    assert after["superficial_gas_velocity"] == before["superficial_gas_velocity"]
    assert fetched == {"agitation", "vessel_volume"}
    edits.reverse(mark)
    assert _read(client, headers, run) == before


def test_scale_withholds_tied_agitation_and_duplicate_temperature(client, headers, monkeypatch):
    _configure_channels()
    monkeypatch.setattr(measurement_channels, "CHUNK_POINTS", 1)
    vessel = _create(client, headers).json()["result"]["id"]
    run = _declare_run(client, headers, vessel, rpm=800, liters=2)
    with SessionLocal() as db:
        chunks = db.scalars(
            select(MeasurementChannel)
            .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
            .where(
                MeasurementChannel.run_id == UUID(run),
                MeasurementType.code.in_(["agitation", "temperature"]),
                MeasurementChannel.chunk_no == 0,
            )
        ).all()
        for chunk in chunks:
            chunk.time_hours = [1.0]
            chunk.first_time_hours = chunk.last_time_hours = 1.0
        db.commit()
    descriptors = _read(client, headers, run)
    assert descriptors["power"]["reason"] == "no_agitation_channel"
    assert descriptors["superficial_gas_velocity"]["reason"] == "no_temperature_channel"
    assert descriptors["vvm"]["value"] == pytest.approx(1)
    summary = client.get(
        "/api/runs/summary",
        params={"ids": run, "columns": "metric:agitation:last"},
        headers=headers,
    )
    assert summary.status_code == 200, summary.text
    [rpm] = summary.json()["runs"][0]["metrics"]
    assert rpm["tie_count"] == 2
    assert rpm["value"] is None


def test_scale_rejects_an_earlier_duplicate_on_an_otherwise_exact_trace(client, headers):
    _configure_channels()
    vessel = _create(client, headers).json()["result"]["id"]
    run = _declare_run(client, headers, vessel, rpm=800, liters=2)
    with SessionLocal() as db:
        temperature = db.scalars(
            select(MeasurementChannel)
            .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
            .where(MeasurementChannel.run_id == UUID(run), MeasurementType.code == "temperature")
        ).one()
        temperature.time_hours = [0.0, 0.0, 1.0]
        temperature.row_index = [0, 1, 2]
        temperature.value = [20, 20, 0]
        temperature.point_count = 3
        db.commit()
    descriptors = _read(client, headers, run)
    assert descriptors["superficial_gas_velocity"]["reason"] == "no_temperature_channel"
    assert descriptors["vvm"]["value"] == pytest.approx(1)


@pytest.mark.reference
def test_scale_window_weights_derived_power_by_time_and_excludes_stopped_endpoint(client, headers):
    _configure_channels()
    vessel = _create(client, headers).json()["result"]["id"]
    run = create_run("Changing stirrer")
    detail = ingest(
        client,
        headers["Authorization"],
        "window.csv",
        "Time (h),Agitation (RPM),Air Flow [NL/min 0°C 1 atm],Temperature (C)\n"
        "0,400,1,0\n1,800,2,0\n4,800,2,0\n5,0,0,0\n",
        run,
    )
    assert detail["status"] == "completed", detail
    base = f"/api/runs/{run}"
    assert _set(client, headers, run, vessel).status_code == 200
    draft = client.get(base + "/scale", headers=headers).json()
    detail = client.get(base, headers=headers).json()
    assert draft["data_revision"] == detail["data_revision"]
    assert draft["catalog_fingerprint"] == detail["catalog_fingerprint"]
    assert draft["suggested"] == [0, 4]
    assert draft["means"] == []
    window = {"start_hours": 0, "end_hours": 4, "volume_l": 2, "viscosity_cp": 3}

    def calculate():
        response = client.put(
            base + "/vessel",
            headers=keyed(headers),
            json={"vessel_id": vessel, "scale_window": window},
        )
        assert response.status_code == 200, response.text
        result = client.get(base + "/scale", headers=headers).json()
        assert result["data_revision"] == response.json()["result"]["data_revision"]
        return result, {r["metric"]: r for r in result["means"]}

    result, means = calculate()
    viewer = {**headers, "Authorization": ingest_session("viewer")}
    assert client.get(base + "/scale", headers=viewer).json() == result
    assert _set(client, viewer, run, None).status_code == 403
    # 576 and 4608 W/m³ for one hour, then 4608 for three hours.
    assert means["power_per_volume"]["value"] == pytest.approx(4104)
    assert means["vvm"]["value"] == pytest.approx(0.9375)
    assert "8,000" in result["warning"]
    assert means["superficial_gas_velocity"]["repair"] == "window"
    window.update(pressure_atm=1, start_hours=1)
    _, means = calculate()
    assert means["superficial_gas_velocity"]["value"] == pytest.approx(0.00251132, abs=1e-7)
    assert means["power_per_volume"]["value"] == pytest.approx(4608)
    assert _read(client, headers, run)["tip_speed"]["value"] == 0
