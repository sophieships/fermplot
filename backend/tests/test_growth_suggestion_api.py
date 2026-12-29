"""Growth suggestions and metric choices through the run API."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.db.corpus.loader import load_corpus
from app.db.database import SessionLocal
from app.models.domain import AssayResult, Run, Workspace
from tests.corpus_loader_fixtures import _one_entry_manifest, adopt_corpus_gas_units
from tests.growth_suggestion_support import (
    DCW,
    FLAT,
    GLUCOSE,
    GROWING,
    HOURS,
    OD,
    TEMPERATURE,
    VCD,
    csv,
    metric_id,
    prepare,
    record_assay,
    relate_celsius_to_kelvin,
    seed_run,
    source_id,
    suggestion,
)
from tests.test_curation_reprocess import _point
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, ingest, keyed, seen_channel
from tests.value_fidelity_oracle import decode_assay_groups

pytestmark = pytest.mark.integration


@pytest.fixture
def auth(requires_postgres, monkeypatch, tmp_path):
    return prepare(monkeypatch, tmp_path)


def _suggested(client, auth, run_id, **params):
    response = suggestion(client, auth, run_id, **params)
    assert response.status_code == 200, response.text
    return response.json()


def _curate(client, auth, path, **body):
    response = client.post(
        f"/api/curation/measurements/{path}",
        json={"reason": "Probe review", "change_reason": "data_curation", **body},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 200, response.text


def test_one_biomass_series_gets_a_window_and_the_evaluators_rate(client, auth):
    run_id = seed_run(client, auth, csv(**{DCW: GROWING, GLUCOSE: FLAT}))

    body = _suggested(client, auth, run_id)

    run = client.get(f"/api/runs/{run_id}", headers={"Authorization": auth}).json()
    assert body["run_id"] == run_id
    assert body["data_revision"] == run["data_revision"]
    assert body["outcome"] == "suggested"
    assert body["quality"] == ["good"]
    assert body["metric"]["code"] == "dry_cell_weight"
    assert body["unit"] == "g/L"
    assert body["acquisition"]["run_id"] == run_id
    assert body["window"] == {
        "start_hours": 0.0,
        "end_hours": 4.0,
        "starts_at_first_reading": True,
    }
    assert body["rate"]["value"] == pytest.approx(0.4, rel=1e-9)
    assert body["rate"]["doubling_time_hours"] == pytest.approx(1.7328679513998633, rel=1e-9)
    assert body["rate"]["r_squared"] == pytest.approx(1.0, rel=1e-9)
    assert (body["rate"]["unit"], body["rate"]["n"]) == ("1/h", 5)
    assert (body["rate"]["outcome"], body["rate"]["reason"]) == ("value", None)
    assert body["accounting"]["included"] == 5
    assert body["accounting"]["outside_window"] == 7
    assert body["search_nonpositive_excluded"] == 0
    assert body["candidates"] == []


def test_flat_biomass_has_no_window_and_no_number(client, auth):
    run_id = seed_run(client, auth, csv(**{DCW: FLAT}))

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "no_window"
    assert body["metric"]["code"] == "dry_cell_weight"
    assert (body["window"], body["rate"], body["accounting"]) == (None, None, None)


def test_a_search_over_its_budget_says_so_and_not_no_window(client, auth, monkeypatch):
    run_id = seed_run(client, auth, csv(**{DCW: GROWING}))
    monkeypatch.setattr("app.services.growth_window.WINDOW_CHECK_BUDGET", 0)

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "search_budget_exceeded"
    assert (body["metric"]["code"], body["unit"]) == ("dry_cell_weight", "g/L")
    assert (body["window"], body["rate"], body["accounting"]) == (None, None, None)


def test_a_run_without_a_biomass_metric_says_so(client, auth):
    run_id = seed_run(client, auth, csv(**{GLUCOSE: GROWING}))

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "no_biomass_metric"
    assert body["message"] == "No biomass, viable-cell or optical-density data on this run"
    assert (body["metric"], body["window"], body["rate"]) == (None, None, None)
    assert [metric["code"] for metric in body["available_metrics"]] == ["glucose"]


def test_optical_density_gets_a_window_without_a_calibration(client, auth):
    run_id = seed_run(client, auth, csv(**{OD: GROWING}))

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "suggested"
    assert body["metric"]["code"] == "od_600"
    assert body["rate"]["value"] == pytest.approx(0.4, rel=1e-9)


@pytest.mark.parametrize("unusable", ["unitless", "censored", "text"])
def test_an_unusable_od_assay_is_not_offered_in_the_picker(client, auth, unusable):
    run_id = seed_run(client, auth, csv(**{GLUCOSE: GROWING}))
    value = {"value_text": "Pending"} if unusable == "text" else {"value_numeric": 1.2}
    assay = record_assay(
        client,
        auth,
        run_id,
        sample_time={"sample_time_hours": 1.0},
        measurement_type_code="od_600",
        unit_symbol="AU",
        **value,
    )
    if unusable != "text":
        fields = (
            {"unit_id": None, "canonical_unit_id": None, "canonical_value_numeric": None}
            if unusable == "unitless"
            else {"censoring": "left"}
        )
        with SessionLocal() as db:
            db.execute(update(AssayResult).where(AssayResult.id == assay["id"]).values(**fields))
            db.commit()

    body = _suggested(client, auth, run_id)
    named = suggestion(client, auth, run_id, metric_id=metric_id("od_600"))

    assert body["outcome"] == "no_biomass_metric"
    assert [metric["code"] for metric in body["available_metrics"]] == ["glucose"]
    assert named.status_code == 404
    assert named.json() == {"detail": {"code": "metric_not_found"}}


def test_an_assay_timed_only_by_wall_clock_needs_a_run_origin(client, auth):
    run_id = seed_run(client, auth, csv(**{OD: GROWING}))
    record_assay(
        client,
        auth,
        run_id,
        sample_time={"sample_ts_utc": "2025-01-01T02:00:00Z"},
        measurement_type_code="dry_cell_weight",
        unit_symbol="g/L",
        value_numeric=1.2,
    )
    run = client.get(f"/api/runs/{run_id}", headers={"Authorization": auth})
    assert run.status_code == 200, run.text
    assert run.json()["origin_ts_utc"] is None

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "suggested"
    assert body["metric"]["code"] == "od_600"
    assert body["available_metrics"] == [body["metric"]]


def test_channel_takes_precedence_over_eligible_assays_of_the_same_metric(client, auth):
    run_id = seed_run(client, auth, csv(**{OD: GROWING}))
    assay = record_assay(
        client,
        auth,
        run_id,
        sample_time={"sample_time_hours": 1.0},
        measurement_type_code="od_600",
        unit_symbol="AU",
        value_numeric=1.2,
    )
    data = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2"},
        headers={"Authorization": auth},
    )
    assert data.status_code == 200, data.text
    assert assay["id"] in {
        result["id"] for result in decode_assay_groups(data.json()["assay_results"])
    }

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "suggested"
    assert body["metric"]["code"] == "od_600"
    assert body["acquisition"]["source_kind"] == "timeseries"
    assert body["rate"]["value"] == pytest.approx(0.4, rel=1e-9)


def test_assay_only_dry_cell_weight_gets_a_window(client, auth):
    run_id = seed_run(client, auth)
    rows = ["sample_code,sample_time_hours,analyte,value,unit,quality"]
    for hour, value in zip(HOURS, GROWING, strict=True):
        quality = "suspect" if hour == 0 else "good"
        rows.append(f"S-{hour},{hour},dry_cell_weight,{1000 * value},mg/L,{quality}")
    detail = ingest(client, auth, "growth-assays.csv", "\n".join(rows), run_id, file_kind="assay")
    assert detail["status"] == "completed", detail

    body = _suggested(client, auth, run_id)
    with_suspect = _suggested(client, auth, run_id, quality="good,suspect")

    assert body["outcome"] == "suggested"
    assert body["acquisition"]["source_kind"] == "assay"
    assert body["metric"]["code"] == "dry_cell_weight"
    assert body["available_metrics"] == [body["metric"]]
    assert body["unit"] == "g/L"
    assert body["window"] == {
        "start_hours": 1.0,
        "end_hours": 5.0,
        "starts_at_first_reading": True,
    }
    assert body["rate"]["value"] == pytest.approx(0.4)
    assert body["accounting"]["quality_excluded"] == 1
    assert with_suspect["window"] == {
        "start_hours": 0.0,
        "end_hours": 4.0,
        "starts_at_first_reading": True,
    }


def test_corpus_run_offers_assay_dry_weight_and_channel_optical_density(client, auth, tmp_path):
    adopt_corpus_gas_units()
    manifest = _one_entry_manifest(tmp_path / "corpus", renamed={"OD 600": OD})
    with SessionLocal() as db:
        workspace = db.get_one(Workspace, INGEST_WORKSPACE_ID)
        loaded = load_corpus(db, manifest, workspace=workspace, actor="acceptance-test")
        assert loaded.created == 1, loaded.errors
        run_id = str(
            db.execute(select(Run.id).where(Run.workspace_id == workspace.id)).scalar_one()
        )

    body = _suggested(client, auth, run_id)
    dry_weight = _suggested(client, auth, run_id, metric_id=metric_id("dry_cell_weight"))
    optical_density = _suggested(client, auth, run_id, metric_id=metric_id("od_600"))

    assert body["outcome"] == "metric_choice_required"
    assert {candidate["metric"]["code"] for candidate in body["candidates"]} == {
        "dry_cell_weight",
        "od_600",
    }
    options = [metric["code"] for metric in body["available_metrics"]]
    assert {"dry_cell_weight", "od_600", "glucose"} <= set(options)
    assert "temperature" not in options
    assert len(options) == len(set(options))
    assert dry_weight["outcome"] == optical_density["outcome"] == "suggested"
    assert dry_weight["acquisition"]["source_kind"] == "assay"
    assert optical_density["acquisition"]["source_kind"] == "timeseries"
    assert (
        dry_weight["available_metrics"]
        == optical_density["available_metrics"]
        == body["available_metrics"]
    )


def test_a_named_metric_whose_unit_has_an_offset_gets_no_log_linear_rate(client, auth):
    relate_celsius_to_kelvin()
    run_id = seed_run(client, auth, csv(**{TEMPERATURE: [20.0 + hour for hour in HOURS]}))

    body = _suggested(client, auth, run_id, metric_id=metric_id("temperature"))

    assert body["outcome"] == "log_unit_incompatible"
    assert body["metric"]["code"] == "temperature"
    assert body["unit"] == "C"
    assert body["acquisition"] is not None
    assert body["window"] is None
    assert body["rate"] is None


def test_two_biomass_metrics_ask_for_a_choice_and_the_choice_is_honoured(client, auth):
    run_id = seed_run(client, auth, csv(**{DCW: FLAT, VCD: GROWING}))

    asked = _suggested(client, auth, run_id)
    chosen = _suggested(client, auth, run_id, metric_id=metric_id("viable_cell_density"))

    assert asked["outcome"] == "metric_choice_required"
    assert sorted(candidate["metric"]["code"] for candidate in asked["candidates"]) == [
        "dry_cell_weight",
        "viable_cell_density",
    ]
    assert asked["rate"] is None
    assert chosen["outcome"] == "suggested"
    assert chosen["metric"]["code"] == "viable_cell_density"


@pytest.mark.parametrize("named", ["glucose", None])
def test_a_named_metric_without_numbers_on_the_run_is_refused(client, auth, named):
    run_id = seed_run(client, auth, csv(**{DCW: GROWING}))

    response = suggestion(
        client, auth, run_id, metric_id=metric_id(named) if named else str(uuid4())
    )

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "metric_not_found"}}


def test_two_acquisitions_of_the_metric_are_never_joined(client, auth):
    run_id = seed_run(client, auth, csv(**{DCW: GROWING}), csv(**{DCW: FLAT}))

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "series_choice_required"
    assert body["rate"] is None
    assert [candidate["unit"] for candidate in body["candidates"]] == ["g/L", "g/L"]
    assert len({candidate["acquisition"]["id"] for candidate in body["candidates"]}) == 2


def test_a_point_override_changes_the_suggestion(client, auth):
    run_id = seed_run(client, auth, csv(**{DCW: GROWING}))
    source = source_id(run_id)

    _curate(
        client,
        auth,
        "edit-value",
        point=_point(source, DCW, 0),
        **seen_channel(source, DCW),
        value_numeric=0.0,
    )
    edited = _suggested(client, auth, run_id)
    _curate(client, auth, "mark-invalid", points=[_point(source, DCW, 3)])
    marked = _suggested(client, auth, run_id)

    assert edited["window"] == {
        "start_hours": 1.0,
        "end_hours": 5.0,
        "starts_at_first_reading": True,
    }
    assert edited["search_nonpositive_excluded"] == 1
    assert marked["window"] == {
        "start_hours": 1.0,
        "end_hours": 6.0,
        "starts_at_first_reading": True,
    }
    assert marked["accounting"]["quality_excluded"] == 1
    assert marked["rate"]["value"] == pytest.approx(0.4, rel=1e-9)


def test_suspect_points_enter_only_when_asked_for(client, auth):
    run_id = seed_run(client, auth, csv(**{DCW: GROWING}))
    source = source_id(run_id)
    _curate(client, auth, "mark-suspect", points=[_point(source, DCW, 0)])

    good = _suggested(client, auth, run_id)
    with_suspect = _suggested(client, auth, run_id, quality="good,suspect")

    assert good["window"] == {
        "start_hours": 1.0,
        "end_hours": 5.0,
        "starts_at_first_reading": True,
    }
    assert good["accounting"]["quality_excluded"] == 1
    assert with_suspect["quality"] == ["good", "suspect"]
    assert with_suspect["window"] == {
        "start_hours": 0.0,
        "end_hours": 4.0,
        "starts_at_first_reading": True,
    }
    assert with_suspect["accounting"]["quality_excluded"] == 0


@pytest.mark.parametrize("quality", ["bad", "good,bad", "suspect", ""])
def test_a_quality_the_evaluator_does_not_select_is_refused(client, auth, quality):
    run_id = seed_run(client, auth, csv(**{DCW: GROWING}))

    response = suggestion(client, auth, run_id, quality=quality)

    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "code": "invalid_growth_suggestion_request",
            "message": "Check the request fields and try again.",
        }
    }
