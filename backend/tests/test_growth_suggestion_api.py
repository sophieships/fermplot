"""The growth suggestion route: every outcome, read from channel rows after overrides."""

from __future__ import annotations

from uuid import uuid4

import pytest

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
    relate_celsius_to_kelvin,
    seed_run,
    source_id,
    suggestion,
)
from tests.test_curation_reprocess import _point
from tests.unit_resolution_support import keyed, seen_channel

pytestmark = pytest.mark.integration


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    return prepare(monkeypatch, tmp_path)


def _suggested(client, api_key, run_id, **params):
    response = suggestion(client, api_key, run_id, **params)
    assert response.status_code == 200, response.text
    return response.json()


def _curate(client, api_key, path, **body):
    response = client.post(
        f"/api/curation/measurements/{path}",
        json={"reason": "Probe review", **body},
        headers=keyed({"X-Api-Key": api_key}),
    )
    assert response.status_code == 200, response.text


def test_one_biomass_series_gets_a_window_and_the_evaluators_rate(client, api_key):
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING, GLUCOSE: FLAT}))

    body = _suggested(client, api_key, run_id)

    run = client.get(f"/api/runs/{run_id}", headers={"X-Api-Key": api_key}).json()
    assert body["run_id"] == run_id
    assert body["data_revision"] == run["data_revision"]
    assert body["outcome"] == "suggested"
    assert body["quality"] == ["good"]
    assert body["metric"]["code"] == "dry_cell_weight"
    assert body["unit"] == "g/L"
    assert body["acquisition"]["run_id"] == run_id
    assert body["window"] == {"start_hours": 0.0, "end_hours": 4.0}
    assert body["rate"]["value"] == pytest.approx(0.4, rel=1e-9)
    assert body["rate"]["doubling_time_hours"] == pytest.approx(1.7328679513998633, rel=1e-9)
    assert body["rate"]["r_squared"] == pytest.approx(1.0, rel=1e-9)
    assert (body["rate"]["unit"], body["rate"]["n"]) == ("1/h", 5)
    assert (body["rate"]["outcome"], body["rate"]["reason"]) == ("value", None)
    assert body["accounting"]["included"] == 5
    assert body["accounting"]["outside_window"] == 7
    assert body["search_nonpositive_excluded"] == 0
    assert body["candidates"] == []


def test_flat_biomass_has_no_window_and_no_number(client, api_key):
    run_id = seed_run(client, api_key, csv(**{DCW: FLAT}))

    body = _suggested(client, api_key, run_id)

    assert body["outcome"] == "no_window"
    assert body["metric"]["code"] == "dry_cell_weight"
    assert (body["window"], body["rate"], body["accounting"]) == (None, None, None)


def test_a_search_over_its_budget_says_so_and_not_no_window(client, api_key, monkeypatch):
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING}))
    monkeypatch.setattr("app.services.growth_window.WINDOW_CHECK_BUDGET", 0)

    body = _suggested(client, api_key, run_id)

    assert body["outcome"] == "search_budget_exceeded"
    assert (body["metric"]["code"], body["unit"]) == ("dry_cell_weight", "g/L")
    assert (body["window"], body["rate"], body["accounting"]) == (None, None, None)


def test_a_run_without_a_biomass_metric_says_so(client, api_key):
    run_id = seed_run(client, api_key, csv(**{GLUCOSE: GROWING, OD: GROWING}))

    body = _suggested(client, api_key, run_id)

    assert body["outcome"] == "no_biomass_metric"
    assert (body["metric"], body["window"], body["rate"]) == (None, None, None)


def test_an_unclassified_metric_is_suggested_only_when_it_is_named(client, api_key):
    run_id = seed_run(client, api_key, csv(**{OD: GROWING}))

    body = _suggested(client, api_key, run_id, metric_id=metric_id("od_600"))

    assert body["outcome"] == "suggested"
    assert body["metric"]["code"] == "od_600"
    assert body["rate"]["value"] == pytest.approx(0.4, rel=1e-9)


def test_a_named_metric_whose_unit_has_an_offset_gets_no_log_linear_rate(client, api_key):
    relate_celsius_to_kelvin()
    run_id = seed_run(client, api_key, csv(**{TEMPERATURE: [20.0 + hour for hour in HOURS]}))

    body = _suggested(client, api_key, run_id, metric_id=metric_id("temperature"))

    assert body["outcome"] == "log_unit_incompatible"
    assert body["metric"]["code"] == "temperature"
    assert body["unit"] == "C"
    assert body["acquisition"] is not None
    assert body["window"] is None
    assert body["rate"] is None


def test_two_biomass_metrics_ask_for_a_choice_and_the_choice_is_honoured(client, api_key):
    run_id = seed_run(client, api_key, csv(**{DCW: FLAT, VCD: GROWING}))

    asked = _suggested(client, api_key, run_id)
    chosen = _suggested(client, api_key, run_id, metric_id=metric_id("viable_cell_density"))

    assert asked["outcome"] == "metric_choice_required"
    assert sorted(candidate["metric"]["code"] for candidate in asked["candidates"]) == [
        "dry_cell_weight",
        "viable_cell_density",
    ]
    assert asked["rate"] is None
    assert chosen["outcome"] == "suggested"
    assert chosen["metric"]["code"] == "viable_cell_density"


@pytest.mark.parametrize("named", ["glucose", None])
def test_a_named_metric_without_numbers_on_the_run_is_refused(client, api_key, named):
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING}))

    response = suggestion(
        client, api_key, run_id, metric_id=metric_id(named) if named else str(uuid4())
    )

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "metric_not_found"}}


def test_two_acquisitions_of_the_metric_are_never_joined(client, api_key):
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING}), csv(**{DCW: FLAT}))

    body = _suggested(client, api_key, run_id)

    assert body["outcome"] == "series_choice_required"
    assert body["rate"] is None
    assert [candidate["unit"] for candidate in body["candidates"]] == ["g/L", "g/L"]
    assert len({candidate["acquisition"]["id"] for candidate in body["candidates"]}) == 2


def test_a_point_override_changes_the_suggestion(client, api_key):
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING}))
    source = source_id(run_id)

    _curate(
        client,
        api_key,
        "edit-value",
        point=_point(source, DCW, 0),
        **seen_channel(source, DCW),
        value_numeric=0.0,
    )
    edited = _suggested(client, api_key, run_id)
    _curate(client, api_key, "mark-invalid", points=[_point(source, DCW, 3)])
    marked = _suggested(client, api_key, run_id)

    assert edited["window"] == {"start_hours": 1.0, "end_hours": 5.0}
    assert edited["search_nonpositive_excluded"] == 1
    assert marked["window"] == {"start_hours": 1.0, "end_hours": 6.0}
    assert marked["accounting"]["quality_excluded"] == 1
    assert marked["rate"]["value"] == pytest.approx(0.4, rel=1e-9)


def test_suspect_points_enter_only_when_asked_for(client, api_key):
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING}))
    source = source_id(run_id)
    _curate(client, api_key, "mark-suspect", points=[_point(source, DCW, 0)])

    good = _suggested(client, api_key, run_id)
    with_suspect = _suggested(client, api_key, run_id, quality="good,suspect")

    assert good["window"] == {"start_hours": 1.0, "end_hours": 5.0}
    assert good["accounting"]["quality_excluded"] == 1
    assert with_suspect["quality"] == ["good", "suspect"]
    assert with_suspect["window"] == {"start_hours": 0.0, "end_hours": 4.0}
    assert with_suspect["accounting"]["quality_excluded"] == 0


@pytest.mark.parametrize("quality", ["bad", "good,bad", "suspect", ""])
def test_a_quality_the_evaluator_does_not_select_is_refused(client, api_key, quality):
    run_id = seed_run(client, api_key, csv(**{DCW: GROWING}))

    response = suggestion(client, api_key, run_id, quality=quality)

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "invalid_growth_suggestion_request"}}
