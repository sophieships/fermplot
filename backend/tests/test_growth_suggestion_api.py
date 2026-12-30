"""Growth suggestions and metric choices through the run API."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import update

from app.db.database import SessionLocal
from app.models.domain import AssayResult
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
from tests.unit_resolution_support import ingest, keyed, seen_channel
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


def test_each_metric_of_one_run_gets_its_own_outcome(client, auth, monkeypatch):
    relate_celsius_to_kelvin()
    run_id = seed_run(
        client,
        auth,
        csv(**{DCW: FLAT, VCD: GROWING, TEMPERATURE: [20.0 + hour for hour in HOURS]}),
    )

    asked = _suggested(client, auth, run_id)
    assert (asked["outcome"], asked["rate"]) == ("metric_choice_required", None)
    assert sorted(candidate["metric"]["code"] for candidate in asked["candidates"]) == [
        "dry_cell_weight",
        "viable_cell_density",
    ]

    chosen = _suggested(client, auth, run_id, metric_id=metric_id("viable_cell_density"))
    assert (chosen["outcome"], chosen["metric"]["code"]) == ("suggested", "viable_cell_density")

    flat = _suggested(client, auth, run_id, metric_id=metric_id("dry_cell_weight"))
    assert (flat["outcome"], flat["metric"]["code"]) == ("no_window", "dry_cell_weight")
    assert (flat["window"], flat["rate"], flat["accounting"]) == (None, None, None)

    offset = _suggested(client, auth, run_id, metric_id=metric_id("temperature"))
    assert (offset["outcome"], offset["unit"]) == ("log_unit_incompatible", "C")
    assert offset["acquisition"] is not None
    assert (offset["window"], offset["rate"]) == (None, None)

    unknown = suggestion(client, auth, run_id, metric_id=str(uuid4()))
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": {"code": "metric_not_found"}}
    for quality in ("bad", "good,bad", "suspect", ""):
        refused = suggestion(client, auth, run_id, quality=quality)
        assert refused.status_code == 422, quality
        assert refused.json() == {
            "detail": {
                "code": "invalid_growth_suggestion_request",
                "message": "Check the request fields and try again.",
            }
        }

    monkeypatch.setattr("app.services.growth_window.WINDOW_CHECK_BUDGET", 0)
    stopped = _suggested(client, auth, run_id, metric_id=metric_id("viable_cell_density"))
    assert (stopped["outcome"], stopped["unit"]) == ("search_budget_exceeded", "cells/mL")
    assert (stopped["window"], stopped["rate"], stopped["accounting"]) == (None, None, None)


def test_a_run_without_usable_biomass_data_says_so(client, auth):
    run_id = seed_run(client, auth, csv(**{GLUCOSE: GROWING}))
    unusable = {
        "text": ({"value_text": "Pending"}, None),
        "censored": ({"value_numeric": 1.2}, {"censoring": "left"}),
        "unitless": (
            {"value_numeric": 1.2},
            {"unit_id": None, "canonical_unit_id": None, "canonical_value_numeric": None},
        ),
    }
    for hour, (value, stored) in enumerate(unusable.values()):
        assay = record_assay(
            client,
            auth,
            run_id,
            sample_time={"sample_code": f"S-{hour}", "sample_time_hours": float(hour)},
            measurement_type_code="od_600",
            unit_symbol="AU",
            **value,
        )
        if stored is not None:
            with SessionLocal() as db:
                db.execute(
                    update(AssayResult).where(AssayResult.id == assay["id"]).values(**stored)
                )
                db.commit()

    body = _suggested(client, auth, run_id)
    named = suggestion(client, auth, run_id, metric_id=metric_id("od_600"))

    assert body["outcome"] == "no_biomass_metric"
    assert body["message"] == "No biomass, viable-cell or optical-density data on this run"
    assert (body["metric"], body["window"], body["rate"]) == (None, None, None)
    assert [metric["code"] for metric in body["available_metrics"]] == ["glucose"]
    assert named.status_code == 404
    assert named.json() == {"detail": {"code": "metric_not_found"}}


def test_an_optical_density_channel_outranks_its_assays_and_an_untimed_assay(client, auth):
    run_id = seed_run(client, auth, csv(**{OD: GROWING}))
    same_metric = record_assay(
        client,
        auth,
        run_id,
        sample_time={"sample_time_hours": 1.0},
        measurement_type_code="od_600",
        unit_symbol="AU",
        value_numeric=1.2,
    )
    record_assay(
        client,
        auth,
        run_id,
        sample_time={"sample_code": "Wall clock", "sample_ts_utc": "2025-01-01T02:00:00Z"},
        measurement_type_code="dry_cell_weight",
        unit_symbol="g/L",
        value_numeric=1.2,
    )
    headers = {"Authorization": auth}
    assert client.get(f"/api/runs/{run_id}", headers=headers).json()["origin_ts_utc"] is None
    data = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2"},
        headers=headers,
    )
    assert data.status_code == 200, data.text
    assert same_metric["id"] in {
        result["id"] for result in decode_assay_groups(data.json()["assay_results"])
    }

    body = _suggested(client, auth, run_id)

    assert body["outcome"] == "suggested"
    assert body["metric"]["code"] == "od_600"
    assert body["available_metrics"] == [body["metric"]]
    assert body["acquisition"]["source_kind"] == "timeseries"
    assert body["rate"]["value"] == pytest.approx(0.4, rel=1e-9)


def test_assay_dry_cell_weight_gets_a_window_and_competes_with_a_channel(client, auth):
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

    detail = ingest(client, auth, "growth-channel.csv", csv(**{OD: GROWING}), run_id)
    assert detail["status"] == "completed", detail
    asked = _suggested(client, auth, run_id)
    assert asked["outcome"] == "metric_choice_required"
    assert sorted(metric["code"] for metric in asked["available_metrics"]) == [
        "dry_cell_weight",
        "od_600",
    ]
    for code, source_kind in (("dry_cell_weight", "assay"), ("od_600", "timeseries")):
        chosen = _suggested(client, auth, run_id, metric_id=metric_id(code))
        assert chosen["outcome"] == "suggested"
        assert chosen["acquisition"]["source_kind"] == source_kind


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
    _curate(client, auth, "mark-suspect", points=[_point(source, DCW, 1)])
    good = _suggested(client, auth, run_id)
    with_suspect = _suggested(client, auth, run_id, quality="good,suspect")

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
    assert good["window"]["start_hours"] == 2.0
    assert good["accounting"]["quality_excluded"] == 2
    assert with_suspect["window"] == marked["window"]
