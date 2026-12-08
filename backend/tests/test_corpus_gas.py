"""Gas provenance and closure on runs loaded from the generated alpha corpus."""

import csv
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.corpus.loader import load_corpus
from app.models.domain import AssayResult, MeasurementChannel, MeasurementType, Run, Unit, Workspace
from scripts.synth_data.campaign_factory import build_campaign
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.simulator import simulate_campaign
from tests.balance_response_fixtures import balance_spec
from tests.response_fixtures import _experiment_with_runs
from tests.retained_balance_fixtures import _activate, _post_preview
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.unit_resolution_support import adopt_default_units

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def gas_corpus(tmp_path_factory):
    directory = tmp_path_factory.mktemp("gas-corpus")
    campaign = build_campaign("alpha_studies")
    pichia = next(run for run in campaign.runs if run.name == "KOM510-OPT03-U03")
    cho = next(run for run in campaign.runs if run.recipe == "cho_fed_batch")
    artifacts = simulate_campaign(
        campaign.model_copy(update={"runs": [pichia, cho]}), RunRecipe(seed=42), directory
    )
    return directory / "manifest.jsonl", artifacts[0].csv_path


@pytest.fixture
def loaded_gas(gas_corpus, scalar_fixture, api_client, monkeypatch):
    fixture = scalar_fixture
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(fixture.root))
    client = api_client(principal=fixture.actor)
    workspace = fixture.actor.active_workspace
    assert workspace is not None
    adopt_default_units(
        {
            "airflow_lpm": "mol/h",
            "inlet_o2_percent": "%",
            "o2_percent": "%",
            "co2_percent": "%",
            "our": "mmol/L*hr",
            "cer": "mmol/L*hr",
            "vessel_volume": "L",
            "sampled_volume": "L",
            "glycerol_conc": "g/L",
            "glycerol_delivered": "kg",
            "methanol_conc": "g/L",
            "methanol_delivered": "kg",
        }
    )
    with Session(fixture.engine) as db:
        loaded = load_corpus(
            db, gas_corpus[0], workspace=db.get_one(Workspace, workspace.id), actor="corpus test"
        )
        assert loaded.created == 2, loaded.errors
        runs = dict(
            db.execute(
                select(Run.name, Run.id).where(Run.run_metadata["synthetic"].astext == "true")
            )
            .tuples()
            .all()
        )
    return SimpleNamespace(fixture=fixture, client=client, runs=runs, run=runs["KOM510-OPT03-U03"])


def test_every_loaded_run_declares_a_gas_source(loaded_gas):
    for run in loaded_gas.runs.values():
        source = loaded_gas.client.get(f"/api/runs/{run}/gas-source")
        assert source.status_code == 200, source.text
        assert source.json()["gas"]["form"] == "composition"


def test_simulated_rates_only_enter_as_reported_gas(loaded_gas):
    rate_codes = {"our", "cer", "cell_specific_productivity", "yield", "productivity"}
    with Session(loaded_gas.fixture.engine) as db:
        for model in (MeasurementChannel, AssayResult):
            loaded = set(
                db.scalars(
                    select(MeasurementType.code)
                    .join(model, model.measurement_type_id == MeasurementType.id)
                    .where(
                        model.run_id.in_(loaded_gas.runs.values()),
                        MeasurementType.code.in_(rate_codes),
                    )
                    .distinct()
                )
            )
            assert loaded <= {"our", "cer"}
    for run in loaded_gas.runs.values():
        response = loaded_gas.client.get(f"/api/runs/{run}/gas-series")
        assert response.status_code == 200, response.text
        reported = {
            item["metric"] for item in response.json()["series"] if item["origin"] == "reported"
        }
        assert reported == {"our", "cer"}


def test_fp510_serves_derived_rq_and_reported_our(loaded_gas):
    response = loaded_gas.client.get(f"/api/runs/{loaded_gas.run}/gas-series")
    assert response.status_code == 200, response.text
    series = {(item["origin"], item["metric"]): item for item in response.json()["series"]}
    peak_outlet_time = 119.75
    for metric, expected in [("our", 146.80), ("cer", 82.23), ("rq", 0.56014)]:
        point = next(
            p for p in series["derived", metric]["points"] if p["time_hours"] == peak_outlet_time
        )
        assert point["value"] == pytest.approx(expected, rel=0.0001)
    for metric in ("our", "cer"):
        assert series["reported", metric]["acquisition_id"] is not None
        assert series["derived", metric]["acquisition_id"] is None


def test_fp510_carbon_closure_reads_composition(loaded_gas):
    lab = loaded_gas
    lab.experiment, _, _ = _experiment_with_runs(lab.client, lab.fixture.engine, runs=0)
    codes = {
        "glycerol_conc",
        "glycerol_delivered",
        "methanol_conc",
        "methanol_delivered",
        "vessel_volume",
        "sampled_volume",
        "airflow_lpm",
        "inlet_o2_percent",
        "o2_percent",
        "co2_percent",
    }
    with Session(lab.fixture.engine) as db:
        db.get_one(Run, lab.run).experiment_id = lab.experiment
        lab.metrics = {
            metric.code: (metric.id, metric.default_unit_id)
            for metric in db.scalars(select(MeasurementType).where(MeasurementType.code.in_(codes)))
            if metric.default_unit_id is not None
        }
        normal_liters = db.scalars(select(Unit.id).where(Unit.symbol == "NL/min 0°C 1 atm")).one()
        db.commit()
    _activate(lab, extra_source_units={"airflow_lpm": [normal_liters]})
    spec = balance_spec("closure:v1")
    spec["calculation"]["parameters"].update(element="carbon", max_bracket_gap_hours=1)
    spec["inputs"]["sampled_volume"] = {
        "metric_id": str(lab.metrics["sampled_volume"][0]),
        "source_kind": "measurements",
    }
    spec["species"] = [
        {
            "inputs": {
                "concentration": {
                    "metric_id": str(lab.metrics[f"{substrate}_conc"][0]),
                    "source_kind": "assay_results",
                },
                "delivered": {
                    "metric_id": str(lab.metrics[f"{substrate}_delivered"][0]),
                    "source_kind": "measurements",
                },
            }
        }
        for substrate in ("glycerol", "methanol")
    ]
    preview = _post_preview(lab, spec)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["snapshot"]["run_gas_source"] is not None
    result = body["result"]
    assert result["outcome"] == "value", (
        result["reason"],
        result["role"],
        body["snapshot"]["run_fact_refusal"],
    )
    assert result["gas"]["outlet_flow_method"] == "remainder"
    assert result["closure"]["terms"]["carbon_dioxide"]["removed_mol"] > 0
    assert result["value"] > 0


def test_fp510_export_pairs_high_outlet_oxygen_with_enriched_inlet(gas_corpus):
    with gas_corpus[1].open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    peak_outlet = max((row for row in rows if row["O2 (%)"]), key=lambda row: float(row["O2 (%)"]))
    assert float(peak_outlet["O2 (%)"]) > 30
    assert float(peak_outlet.get("Inlet O2 (%)", 0)) / 100 > 0.21
    assert float(peak_outlet["Inlet O2 (%)"]) > float(peak_outlet["O2 (%)"])
