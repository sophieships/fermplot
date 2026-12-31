"""Admission of a measurement requires an exact metric match or a confirmed mapping."""

from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, Run
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.workers.ingestion import IngestionWorker
from tests.channel_eligibility_fixtures import channel_point_reasons
from tests.factories.access_requests import commit_workspace
from tests.factories.users import commit_membership, commit_user, session_authorization
from tests.unit_resolution_support import (
    adopt_default_units,
    channel_rows,
    choose_mapping_and_reprocess,
    create_run,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
    run_data_admission,
)

pytestmark = pytest.mark.integration

FUZZY_HEADER = "Glucosee (mg/L)"


@pytest.fixture
def auth(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _reasons(run_id):
    with SessionLocal() as db:
        return list(
            channel_point_reasons(db, UUID(str(run_id)), unit_evidence_fingerprints(db)).values()
        )


def _reprocess(client, auth, data_source_id):
    response = client.post(
        f"/api/ingestions/{data_source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code in {200, 202}, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None


def test_a_fuzzy_match_waits_for_confirmation_and_a_reprocess(auth, client):
    run_id = create_run("fuzzy-mapping")
    detail = ingest(client, auth, "fuzzy.csv", f"Time (h),{FUZZY_HEADER}\n0,1000\n", run_id)
    assert detail["status"] == "completed", detail

    mapping = mapping_for(run_id, FUZZY_HEADER)
    assert mapping.measurement_type_id is None
    assert mapping.candidates_json == ["glucose"]
    (source,) = channel_rows(run_id, FUZZY_HEADER)
    assert source.measurement_type_id is None and source.value == [1000]
    confirmed = client.patch(
        f"/api/metric-mappings/{mapping.id}",
        json={"measurement_type_code": "glucose", "confirm": True},
        headers=keyed({"Authorization": auth}),
    )
    assert confirmed.status_code == 200, confirmed.text
    assert run_data_admission(client, auth, run_id)[0] == {}
    _reprocess(client, auth, detail["data_source_id"])
    assert run_data_admission(client, auth, run_id) == ({"glucose": [1.0]}, [])


@pytest.mark.parametrize(("confirmed", "expected"), [(False, "mapping_unconfirmed"), (True, None)])
def test_evidence_without_a_resolution_method_proves_no_exact_match(
    auth, client, confirmed, expected
):
    run_id = create_run("evidence-before-resolution-method")
    ingest(client, auth, "old.csv", "Time (h),Glucose (mg/L)\n0,1000\n", run_id)
    with SessionLocal() as db:
        channel = db.get_one(MeasurementChannel, channel_rows(run_id, "Glucose (mg/L)")[0].id)
        assert channel.unit_evidence is not None
        evidence = dict(channel.unit_evidence)
        del evidence["mapping_resolution_method"]
        evidence["mapping_confirmed"] = confirmed
        channel.unit_evidence = evidence
        db.commit()

    assert _reasons(run_id) == [expected]


def test_plain_csv_offers_the_previous_answer_without_binding_again(auth, client):
    first = create_run("first answer")
    column = "Auxiliary, jacket"
    text = f'Time (h),"{column}",Temperature (°C),Temperature (ambient)\n0,18,37,21\n'
    detail = ingest(client, auth, "jacket.csv", text, first)
    assert detail["status"] == "completed"
    assert list(channel_rows(first, "Temperature (°C)")[0].value) == [37]
    mapping = mapping_for(first, column)
    assert mapping.measurement_type_id is None
    assert mapping.unit_symbol_raw == "jacket"
    assert not mapping.candidates_json
    assert mapping_for(first, "Temperature (ambient)").unit_symbol_raw == "ambient"
    assigned = client.patch(
        f"/api/metric-mappings/{mapping.id}",
        json={"measurement_type_code": "temperature", "confirm": True},
        headers=keyed({"Authorization": auth}),
    )
    assert assigned.status_code == 200, assigned.text

    other = commit_workspace("other-lab", "Other lab")
    user = commit_user("other@example.test")
    commit_membership(user, other, "admin")
    with SessionLocal() as db:
        run = Run(workspace_id=other, name="independent", status="completed", timezone="UTC")
        db.add(run)
        db.commit()
        other_run = str(run.id)
    ingest(client, session_authorization(user), "other.csv", text, other_run)
    assert not mapping_for(other_run, column).candidates_json

    second = create_run("second answer")
    ingest(client, auth, "next.csv", text.replace("18,37", "19,36"), second)
    question = mapping_for(second, column)
    assert question.measurement_type_id is None
    assert question.candidates_json == ["temperature"]
    declined = client.patch(
        f"/api/metric-mappings/{question.id}",
        json={"dismiss": True},
        headers=keyed({"Authorization": auth}),
    )
    assert declined.status_code == 200, declined.text
    _reprocess(client, auth, question.data_source_id)
    kept = mapping_for(second, column)
    assert kept.is_confirmed and not kept.candidates_json and kept.measurement_type_id is None
    assert not channel_rows(second, column)


def test_an_unknown_scale_survives_metric_confirmation(auth, client):
    adopt_default_units({"temperature": "C", "product_concentration": "g/L"})
    run = create_run("unknown scale")
    column = "Temperature [°F]"
    detail = ingest(
        client,
        auth,
        "scale.csv",
        f'Time (h),pH,{column},"Temperature, fahrenheit",Temperature (°C) [°F],'
        "Glucose [mg/dl],Average Diameter (nm),Titer (µg/mL)\n0,7,98.6,98.6,98.6,100,16000,1000\n",
        run,
    )
    for heading, unit, candidate in [
        (column, "°F", "temperature"),
        ("Temperature, fahrenheit", "fahrenheit", "temperature"),
        ("Temperature (°C) [°F]", "°F", "temperature"),
        ("Glucose [mg/dl]", "mg/dl", "glucose"),
        ("Average Diameter (nm)", "nm", "cell_diameter"),
    ]:
        mapping = mapping_for(run, heading)
        assert mapping.candidates_json == [candidate]
        assert mapping.unit_symbol_raw == unit
        assert mapping.unit_resolution == "explicit_unresolved"
    choose_mapping_and_reprocess(
        client,
        auth,
        run,
        column,
        detail["data_source_id"],
        {"measurement_type_code": "temperature"},
    )
    kept = mapping_for(run, column)
    assert kept.is_confirmed and kept.unit_symbol_raw == "°F"
    assert kept.unit_id is None and kept.unit_resolution == "explicit_unresolved"
    assert channel_rows(run, column)[0].value == [98.6]
    admitted, exclusions = run_data_admission(client, auth, run)
    assert "temperature" not in admitted
    assert ("temperature", "reported_unit_unresolved", 1) in exclusions
    assert channel_rows(run, "pH")[0].value == [7]
    assert channel_rows(run, "Titer (µg/mL)")[0].value == [1]


@pytest.mark.parametrize(
    ("headings", "kept", "candidate"),
    [
        (("pH", "pH offline"), "pH", "ph"),
        (("pH (offline)", "pH"), "pH", "ph"),
        (("pH 1", "pH 2"), None, "ph"),
        (("T1 (°C)", "T2 (°C)"), None, "temperature"),
        (("Temperature, jacket", "Temperature (°C)"), "Temperature (°C)", "temperature"),
    ],
)
def test_competing_readings_leave_the_clear_columns_in_place(
    auth, client, headings, kept, candidate
):
    run = create_run("competing readings")
    detail = ingest(
        client,
        auth,
        "probes.csv",
        f'Time (h),Glucose (g/L),"{headings[0]}","{headings[1]}"\n0,2,7,8\n',
        run,
    )
    assert detail["status"] == "completed", detail
    assert channel_rows(run, "Glucose (g/L)")[0].value == [2]
    for index, heading in enumerate(headings):
        if heading == kept:
            assert channel_rows(run, heading)[0].value == [7 + index]
        else:
            mapping = mapping_for(run, heading)
            assert mapping.measurement_type_id is None and mapping.candidates_json == [candidate]
            (source,) = channel_rows(run, heading)
            assert source.measurement_type_id is None and source.value == [7 + index]
