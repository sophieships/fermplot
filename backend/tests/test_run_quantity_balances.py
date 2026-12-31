from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ScientificInputManifest
from app.workers.response_control import QUANTITY_KIND
from tests.balance_response_fixtures import (
    _assays,
    _cells,
    _compute,
    _define,
    _fed_yield,
    _formation_spec,
    _review_metrics,
    balance_spec,
)
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.response_fixtures import claim_response, run_claimed
from tests.retained_balance_fixtures import _activate, _online, _probe, publish_convention
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def test_preview_names_the_missing_working_volume(jobs_lab):
    spec = _formation_spec(jobs_lab)
    _activate(jobs_lab)
    path = f"/api/runs/{jobs_lab.run}/quantities"
    preview = jobs_lab.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    result = preview.json()["value"]["result"]
    assert (result["outcome"], result["reason"]) == ("missing", "no_volume_channel")
    assert jobs_lab.client.get(path).json() == []
    spec["inputs"]["sampled_volume"] = spec["inputs"]["concentration"]
    invalid = jobs_lab.client.post(path + "/preview", json=spec)
    assert invalid.status_code == 422, invalid.text
    assert "balance_role_invalid" in invalid.text


def test_fed_yield_uses_the_experiment_balance_and_reviewed_volume(jobs_lab, monkeypatch):
    lab = jobs_lab
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(lab.fixture.root))
    spec = _fed_yield(lab)
    definitions = _define(lab, Yield=spec)
    _activate(lab)
    _compute(lab, definitions)
    study = _cells(lab, definitions)["Yield"]["scalar"]
    path = f"/api/runs/{lab.run}/quantities"
    inputs = lab.client.get(path + "/inputs")
    assert inputs.status_code == 200, inputs.text
    assert {"glucose", "ethanol"} <= {s["species"] for s in inputs.json()["series"]}
    preview = lab.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    response = lab.client.post(
        path,
        json={
            "action": "declare",
            "name": "Ethanol on glucose",
            "spec": spec,
            "review": preview.json()["review"],
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    claim = claim_response(lab.fixture.engine, QUANTITY_KIND)
    refusal = run_claimed(claim, database_url=lab.database_url, storage_root=lab.fixture.root)
    assert refusal is None, refusal
    (record,) = lab.client.get(path).json()
    result = record["published"]["value"]["result"]
    assert result["value"] == study["value"] == pytest.approx(0.346218, abs=5e-7)
    assert result["basis"] == "g/g"
    assert result["accounting"] == study["accounting"]
    page = lab.client.get(
        path + "/readings", params={"analysis_id": record["published"]["analysis_run_id"]}
    )
    assert page.status_code == 200, page.text
    assert {"formed_concentration", "consumed_concentration"} <= {
        row["role"] for row in page.json()["readings"]
    }
    assert {plot["role"] for plot in page.json()["plots"]} >= {
        "formed_concentration",
        "consumed_concentration",
    }
    with Session(lab.fixture.engine) as db:
        manifest = db.get_one(ScientificInputManifest, UUID(record["published"]["manifest_id"]))
        choices = {entry["key"] for entry in manifest.context["choices"]}
        assert {"response_acquisition", "balance_parameters"} <= choices
    assert record["published"]["stale_reasons"] == []
    publish_convention(lab, 4, 0.25)
    (updated,) = lab.client.get(path).json()
    assert updated["published"]["stale_reasons"] == ["convention_changed"]
    assert (
        updated["published"]["value"]["convention_version"]
        == preview.json()["value"]["convention_version"]
    )


def test_yield_uses_the_selected_delivery_counter(jobs_lab):
    lab = jobs_lab
    _review_metrics(lab, glucose_delivered="g")
    _probe(lab, readings="0,1\n10,2\n")
    _assays(lab, "S0,0,0,10\nS10,10,2,3\n", "ethanol_conc", "glucose")
    _online(lab, "counter.csv", "0,0\n10,6\n", {"Delivered (g)": ("glucose_delivered", "g")})
    _activate(lab)
    path = f"/api/runs/{lab.run}/quantities"
    (counter,) = (
        s
        for s in lab.client.get(path + "/inputs").json()["series"]
        if s["quantity_kind"] == "cumulative_amount_delivered"
    )
    spec = balance_spec(
        "yield:v1",
        formed_concentration=lab.metrics["ethanol_conc"][0],
        consumed_concentration=lab.metrics["glucose"][0],
    )
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    spec["inputs"]["consumed_delivered"] = {
        "metric_id": counter["metric_id"],
        "source_kind": "measurements",
        "acquisition_selection": {
            "policy": "explicit_per_run:v1",
            "bindings": [{"run_id": str(lab.run), "acquisition_id": counter["acquisition"]["id"]}],
        },
    }
    preview = lab.client.post(path + "/preview", json=spec)
    assert preview.status_code == 200, preview.text
    result = preview.json()["value"]["result"]
    assert result["value"] == pytest.approx(0.4), result
