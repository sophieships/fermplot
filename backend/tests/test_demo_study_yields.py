"""Read authored demo yields and productivity against clean corpus balances."""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.db.adapt_demo_studies import (
    apply_clock_alignments,
    apply_study_plan,
    build_study_plan,
    plan_clock_alignments,
)
from app.db.corpus.loader import load_corpus, read_manifest
from app.db.corpus.studies import StudiesSidecar
from app.db.demo_study_inputs import load_catalog, resolve_corpus_runs
from app.db.seeds.runner import seed_metrics
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.db.study_api import Journal, StudyApi
from app.models.domain import MeasurementType, Workspace
from app.schemas.catalogue_readiness import PilotCataloguePlan, PilotMetricApproval
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.upload_storage import resolve_upload_storage_dir
from scripts.analysis_scoring.results import Measured
from scripts.analysis_scoring.score import TOLERANCES_PATH
from scripts.analysis_scoring.scoring import MEDIAN, P95, nearest_rank, relative_error
from scripts.synth_data.studies.definitions import (
    BACILLUS_MEDIUM_PH,
    CHO_FEED_DOE,
    ECOLI_INDUCTION_DOE,
    PENICILLIN_GOLDEN,
    PICHIA_METHANOL,
    YEAST_CLONES_STUDY,
)
from scripts.synth_data.studies.productivity import PRODUCTIVITY_LABEL
from scripts.synth_data.studies.sidecar import observed_productivity_run
from tests.corpus_loader_fixtures import PREVIEW_DIR, _seed_demo_author, adopt_corpus_gas_units
from tests.demo_board_fixtures import ClientApi
from tests.response_fixtures import claim_response, publish_claimed_response
from tests.retained_execution_fixtures import retained_allowance
from tests.unit_resolution_support import adopt_default_units

pytestmark = pytest.mark.integration


def _preview_studies(entries):
    studies = {
        "ecoli_recombinant": ECOLI_INDUCTION_DOE,
        "cho_fed_batch": CHO_FEED_DOE,
        "pichia_methanol": PICHIA_METHANOL,
        "yeast_ethanol": YEAST_CLONES_STUDY,
        "bacillus_secreted": BACILLUS_MEDIUM_PH,
        "penicillium_penicillin": PENICILLIN_GOLDEN,
    }
    return StudiesSidecar.model_validate(
        {
            "corpus_name": entries[0]["corpus_name"],
            "generator_revision": entries[0]["generator_revision"],
            "studies": [
                {
                    "key": study.key,
                    "name": study.name,
                    "experiment_type": study.experiment_type,
                    "units": [
                        {
                            "label": entry["run_name"],
                            "position": index,
                            "corpus_run_key": entry["corpus_run_key"],
                            "sample_role": "treatment",
                            "productivity": observed_productivity_run(
                                PREVIEW_DIR / entry["csv_path"],
                                json.loads((PREVIEW_DIR / entry["truth_path"]).read_text()),
                            ),
                        }
                        for index, entry in enumerate(
                            (entry for entry in entries if entry["model_key"] == model), 1
                        )
                    ],
                    "responses": [
                        response.model_copy(update={"is_primary": True, "position": 1})
                        if response.method == "yield:v1"
                        else response.model_copy(update={"position": 2})
                        for response in study.responses
                        if response.method in {"yield:v1", "volumetric_productivity:v1"}
                    ],
                }
                for model, study in studies.items()
            ],
        }
    )


def _approve_yield_metrics(db):
    units = {
        "product_concentration": "g/L",
        "ethanol_conc": "g/L",
        "penicillin_conc": "g/L",
        "methanol_conc": "g/L",
        "glucose": "g/L",
        "glucose_delivered": "kg",
        "methanol_delivered": "kg",
        "sampled_volume": "L",
        "vessel_volume": "L",
    }
    adopt_corpus_gas_units()
    adopt_default_units(units)
    catalogue = load_bounded_catalogue(db)
    metrics = db.scalars(select(MeasurementType).where(MeasurementType.code.in_(units)))
    plan = PilotCataloguePlan(
        schema_version=2,
        expected_catalogue_digest=catalogue_snapshot(*catalogue)["catalogue_digest"],
        reviewer="Demo yield fixture",
        reviewed_at=datetime(2026, 12, 1, tzinfo=UTC),
        metrics=[
            PilotMetricApproval(
                metric_id=metric.id,
                canonical_unit_id=metric.default_unit_id,
                absent_unit="withhold",
                source_unit_ids=[metric.default_unit_id],
                rationale="Identity conversions for demo yield channels",
            )
            for metric in metrics
        ],
    )
    register_pilot_plan(db, plan=plan, operator="Demo yield fixture", activate=True)
    db.commit()


def test_preview_corpus_publishes_demo_balances_within_scoring_limits(
    development_db, guarded_database, api_client, monkeypatch, tmp_path
):
    db = development_db
    root = resolve_upload_storage_dir()
    workspace = db.get_one(Workspace, DEVELOPMENT_SANDBOX_ID)
    seed_metrics(db)
    author = _seed_demo_author(db, monkeypatch, workspace)
    _approve_yield_metrics(db)
    retained_allowance(db.bind, root)
    manifest = PREVIEW_DIR / "manifest.jsonl"
    summary = load_corpus(db, manifest, workspace=workspace, actor=author.display_name)
    assert not summary.errors, summary.errors
    entries = read_manifest(manifest)
    sidecar = _preview_studies(entries)

    monkeypatch.setenv("AUTH_MODE", "jwt")
    client = api_client(base_url="https://testserver")
    login = client.post(
        "/api/auth/login",
        json={"email": author.email, "password": "corpus-fixture-password"},
    )
    assert login.status_code == 200, login.text
    client.headers["X-Workspace-ID"] = str(workspace.id)

    class WorkerApi(ClientApi, StudyApi):
        def wait_batch(self, experiment_id, batch_id, expected):
            for _ in range(expected):
                publish_claimed_response(
                    db.bind,
                    claim_response(db.bind),
                    database_url=guarded_database.database_url,
                    storage_root=root,
                )
            return StudyApi.wait_batch(self, experiment_id, batch_id, expected)

    api = WorkerApi(client)
    runs = resolve_corpus_runs(api, sidecar)
    plan = build_study_plan(sidecar, runs, load_catalog(api))
    journal = Journal(tmp_path / "journal.json", {})
    apply_clock_alignments(api, plan_clock_alignments(api, runs), journal, interval_s=0)
    authored = apply_study_plan(api, plan, journal)
    truth_by_run = {
        runs[entry["corpus_run_key"]]["id"]: json.loads(
            (PREVIEW_DIR / entry["truth_path"]).read_text()
        )["balance"]
        for entry in entries
    }
    yield_errors = []
    productivity_errors = []
    for study in authored:
        matrix = api.request("GET", f"/api/experiments/{study['experiment_id']}/matrix")
        productivity_id = next(
            response["id"]
            for response in matrix["responses"]
            if response["label"] == PRODUCTIVITY_LABEL
        )
        for row in matrix["rows"]:
            [cell] = [cell for cell in row["cells"] if cell["response_id"] != productivity_id]
            result = cell["scalar"]
            assert cell["freshness"] == "current" and result["outcome"] == "value", result
            assert result["basis"] == "g/g"
            balance = truth_by_run.pop(row["id"])
            truth = balance["product_yield"]
            assert result["actual_start_hours"] == pytest.approx(truth["start_hours"])
            assert result["actual_end_hours"] == pytest.approx(truth["end_hours"])
            yield_errors.append(relative_error(Measured(result["value"], truth["value_g_per_g"])))
            [cell] = [cell for cell in row["cells"] if cell["response_id"] == productivity_id]
            result = cell["scalar"]
            truth = balance["volumetric_productivity"]
            assert cell["freshness"] == "current" and result["outcome"] == "value", result
            assert result["unit"] == "g/(L·h)"
            assert result["actual_start_hours"] == pytest.approx(truth["start_hours"])
            assert result["actual_end_hours"] == pytest.approx(truth["end_hours"])
            opening = result["opening_amount"]
            assert opening["source"] == truth["opening_source"]
            assert opening["time_hours"] == pytest.approx(truth["opening_hours"])
            productivity_errors.append(
                relative_error(Measured(result["value"], truth["final_pre_harvest"]))
            )
    assert not truth_by_run
    tolerances = json.loads(TOLERANCES_PATH.read_text())
    for quantity, errors in (
        ("ethanol_yield_on_glucose", yield_errors),
        ("volumetric_productivity", productivity_errors),
    ):
        limits = tolerances[quantity]
        errors.sort()
        assert len(errors) >= tolerances["minimum_runs"]["median"]
        assert nearest_rank(errors, MEDIAN) <= limits["median"]
        if len(errors) >= tolerances["minimum_runs"]["p95"]:
            assert nearest_rank(errors, P95) <= limits["p95"]
