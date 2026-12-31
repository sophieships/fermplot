import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.domain import AssayResult
from tests.balance_response_fixtures import _assays
from tests.retained_balance_fixtures import _activate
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
