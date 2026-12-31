import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.domain import AssayResult
from tests.balance_response_fixtures import _ASSAY, _assays, _review_metrics
from tests.retained_balance_fixtures import _activate, _online, _upload
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def test_an_unspecified_assay_method_cannot_select_rows_of_another_method(lab):
    _assays(lab, "A,0,1\nB,1,2\nC,2,8\n", "glucose")
    with Session(lab.fixture.engine) as db, db.begin():
        rows = db.scalars(select(AssayResult).where(AssayResult.run_id == lab.run)).all()
        assert len({row.acquisition_id for row in rows}) == 1
        db.execute(update(AssayResult).where(AssayResult.id == rows[0].id).values(method="HPLC"))
    _activate(lab)
    response = lab.client.get(lab.url + "/quantities/inputs")
    assert response.status_code == 200, response.text
    assert [
        (item["assay_method"], item["reading_count"]) for item in response.json()["series"]
    ] == [("HPLC", 1)]
    selected = response.json()["series"][0]
    spec = {
        "input": {
            "metric_id": selected["metric_id"],
            "source_kind": "assay_results",
            "acquisition_selection": {
                "policy": "explicit_per_run:v1",
                "bindings": [
                    {"run_id": str(lab.run), "acquisition_id": selected["acquisition"]["id"]}
                ],
            },
        },
        "output": {"unit_id": selected["unit_id"]},
        "calculation": {"method": "last:v1"},
    }
    refused = lab.client.post(lab.url + "/quantities/preview", json=spec)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "ambiguous_assay_method"


def test_growth_search_uses_only_the_approved_source_units(lab):
    _review_metrics(lab, dry_cell_weight="g/L")
    _upload(
        lab,
        "biomass.csv",
        _ASSAY
        + "S0,0,dry_cell_weight,1,g/L,DCW,I1\n"
        + "S1,1,dry_cell_weight,2,g/L,DCW,I1\n"
        + "S2,2,dry_cell_weight,4,g/L,DCW,I1\n"
        + "S3,3,dry_cell_weight,8000,mg/L,DCW,I1\n",
    )
    _activate(lab)
    response = lab.client.get(lab.url + "/quantities/inputs")
    assert response.status_code == 200, response.text
    (biomass,) = response.json()["series"]
    assert biomass["points"] == [[0, 1], [1, 2], [2, 4]]
    assert biomass["suggested"] == {"kind": "interval", "start_hours": 0, "end_hours": 2}


def test_picker_omits_only_the_incomplete_channel_and_assay(lab):
    _online(
        lab,
        "probe.csv",
        "0,1,1\n1,bad,2\n2,4,3\n3,8,4\n",
        {"Volume (L)": ("vessel_volume", "L"), "Weight (g)": ("vessel_weight", "g")},
    )
    _assays(lab, "A,0,1,2\nB,1,n.d.,3\nC,2,4,4\n", "glucose", "lactate_conc")
    _activate(lab)
    reply = lab.client.get(lab.url + "/quantities/inputs")
    assert reply.status_code == 200, reply.text
    assert {row["metric_id"] for row in reply.json()["series"]} == {
        str(lab.metrics["vessel_weight"][0]),
        str(lab.metrics["lactate_conc"][0]),
    }
