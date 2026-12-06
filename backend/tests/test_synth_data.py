"""Tests for the v0.2 synthetic bioprocess data generator."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import time
from itertools import pairwise
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.csv_processor import CSVProcessor
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.assays import assay_metrics
from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
from app.db.corpus.loader import load_corpus
from app.db.corpus.loader import read_manifest as _read_corpus_manifest
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.corpus.organisms import CORPUS_ORGANISMS
from app.db.seeds.runner import seed_metrics
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AssayResult,
    CorpusLoad,
    DataSource,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    Workspace,
)
from app.services.metric_resolver import MetricResolver
from app.services.upload_storage import resolve_upload_path
from scripts.synth_data.campaign_factory import (
    PROGRAMS,
    build_campaign,
    generated_campaign_names,
)
from scripts.synth_data.generate import _load_campaign
from scripts.synth_data.models import Artifact, PathologySpec, RunRecipe
from scripts.synth_data.organisms.ecoli_glucose import (
    _clean_trajectory_carbon_audit,
    simulate_clean,
)
from scripts.synth_data.organisms.parametric import default_phases
from scripts.synth_data.organisms.registry import get_simulator
from scripts.synth_data.sensors import sample_metric
from scripts.synth_data.simulator import simulate_campaign, simulate_recipe
from scripts.synth_data.visual_qa import _load_corpus, _parse_csv, _qa_report, _read_manifest

pytestmark = pytest.mark.synth

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"


def test_single_recipe_writes_csv_and_truth(tmp_path):
    artifact = simulate_recipe(RunRecipe(seed=42), tmp_path)

    assert artifact.csv_path.exists()
    assert artifact.truth_path.exists()
    assert artifact.csv_path.read_text().startswith(
        "Time (h),OD 600,Product (kg),Time (h).1,DO (%)"
    )
    truth = json.loads(artifact.truth_path.read_text())
    assert truth["balance"]["carbon_closure_fraction"] <= 0.02
    carbon_audit = truth["balance"]["clean_trajectory_carbon_audit"]
    assert carbon_audit["closure_fraction"] <= 0.02
    assert carbon_audit["residual_substrate_carbon_mol"] >= 0
    assert carbon_audit["biomass_carbon_mol"] > 0
    assert carbon_audit["product_carbon_mol"] > 0
    assert carbon_audit["offgas_co2_carbon_mol"] > 0
    assert carbon_audit["byproduct_carbon_mol"] >= 0
    assert (
        abs(carbon_audit["accounted_carbon_mol"] - carbon_audit["input_carbon_mol"])
        / carbon_audit["input_carbon_mol"]
        <= 0.02
    )
    assert truth["balance"]["gas_closure_fraction"] <= 0.05
    assert truth["balance"]["volume_closure_l"] == 0.0
    assert truth["truth_metrics"]["final_product_g_per_L"] > 0
    # Whole-run yield: the induced production phase spends feed carbon on product, maintenance
    # and CO2 while biomass barely grows, so it sits well under the batch-phase ~0.45 g/g.
    assert 0.18 <= truth["truth_metrics"]["Yxs_observed_g_per_g"] <= 0.6
    assert 0.3 <= truth["truth_metrics"]["mu_max_observed_1_per_h"] <= 0.9
    assert 20 <= truth["truth_metrics"]["peak_OUR_mmol_per_L_per_h"] <= 800
    assert truth["truth_metrics"]["max_dcw_g_per_L"] <= 60


@pytest.mark.parametrize(
    ("name", "stem"),
    [("run_1007_dropout", "run_1007_dropout"), ("dropout", "run_1007_dropout")],
)
def test_artifact_file_names_carry_the_seed_prefix_once(tmp_path, name, stem):
    artifact = simulate_recipe(RunRecipe(seed=1007, name=name), tmp_path)

    assert artifact.csv_path == tmp_path / f"{stem}.csv"
    assert artifact.truth_path == tmp_path / f"{stem}.truth.json"


def test_carbon_audit_requires_byproduct_field():
    sim = simulate_clean(RunRecipe(seed=42))
    rows = [dict(row) for row in sim.rows]
    del rows[-1]["Byproduct Carbon (mol)"]

    with pytest.raises(RuntimeError, match="Byproduct Carbon"):
        _clean_trajectory_carbon_audit(rows)


def test_generator_is_deterministic(tmp_path):
    first = simulate_recipe(RunRecipe(seed=7), tmp_path / "first")
    second = simulate_recipe(RunRecipe(seed=7), tmp_path / "second")

    first_hash = hashlib.sha256(first.csv_path.read_bytes()).hexdigest()
    second_hash = hashlib.sha256(second.csv_path.read_bytes()).hexdigest()
    assert first_hash == second_hash
    assert first.truth == second.truth


def test_quality_rule_campaign_declares_expected_pathologies(tmp_path):
    campaign = _load_campaign("quality_rule_test_suite")
    artifacts = simulate_campaign(campaign, RunRecipe(), tmp_path)

    expected_by_recipe = {
        artifact.truth["recipe"]: artifact.truth["expected_validation_flags"]
        for artifact in artifacts
    }
    assert expected_by_recipe["clean"] == []
    assert expected_by_recipe["do_probe_spike"] == [
        {"metric": "DO (%)", "rule": "spike", "time_hours": 12.5, "start_h": None, "end_h": None}
    ]
    assert expected_by_recipe["ph_probe_flatline"][0]["rule"] == "flatline"
    assert expected_by_recipe["temp_warmup"][0]["rule"] == "warmup"
    assert expected_by_recipe["negative_glucose"][0]["rule"] == "impossible"
    assert expected_by_recipe["range_excursion"][0]["rule"] == "range"
    assert expected_by_recipe["dropout"] == []


def test_comparison_campaign_low_product_runs_make_less_product(tmp_path):
    campaign = _load_campaign("comparison_25run_screen")
    chosen = {"comparison_run_24", "comparison_low_product_21"}
    campaign = campaign.model_copy(
        update={"runs": [run for run in campaign.runs if run.name in chosen]}
    )
    artifacts = simulate_campaign(campaign, RunRecipe(), tmp_path)

    final_products = {
        artifact.truth["recipe"]: artifact.truth["truth_metrics"]["final_product_g_per_L"]
        for artifact in artifacts
    }
    assert final_products["comparison_low_product_21"] < final_products["comparison_run_24"]


@pytest.mark.parametrize(
    ("model_key", "organism", "expected_metric"),
    [
        ("ecoli_recombinant", "E. coli BL21(DE3)", "max_dcw_g_per_L"),
        ("cho_fed_batch", "CHO-K1", "max_vcd_10e6_cells_per_mL"),
        ("pichia_methanol", "Komagataella phaffii", "max_methanol_g_per_L"),
        ("yeast_ethanol", "Saccharomyces cerevisiae", "final_ethanol_g_per_L"),
        ("bacillus_secreted", "Bacillus subtilis", "max_protease_AU_per_mL"),
        ("penicillium_penicillin", "Penicillium chrysogenum", "max_viscosity_cP"),
    ],
)
def test_company_history_organism_models_write_plausible_artifacts(
    tmp_path: Path,
    model_key: str,
    organism: str,
    expected_metric: str,
):
    artifact = simulate_recipe(
        RunRecipe(
            name=f"{model_key}_smoke",
            seed=91,
            model_key=model_key,
            organism=organism,
            product="demo product",
            duration_h=48.0 if model_key != "cho_fed_batch" else 168.0,
            dt_h=0.1 if model_key != "penicillium_penicillin" else 0.2,
            feed_start_h=8.0,
            induction_h=18.0,
        ),
        tmp_path,
    )

    assert artifact.csv_path.exists()
    truth = json.loads(artifact.truth_path.read_text())
    assert truth["model_key"] == model_key
    assert truth["truth_metrics"][expected_metric] > 0
    assert truth["phases"]
    assert truth["events"]
    assert truth["series_groups"]
    with artifact.csv_path.open() as handle:
        columns = next(csv.reader(handle))
    assert "Productivity (g/L/h)" not in columns
    assert "Yield (%)" not in columns


def test_fp510_history_reference_exports_the_reported_productivity(tmp_path):
    campaign = build_campaign("alpha_studies")
    reference = next(run for run in campaign.runs if run.corpus_run_key == "history:KOM510-0003")
    campaign = campaign.model_copy(update={"runs": [reference]})

    [artifact] = simulate_campaign(campaign, RunRecipe(), tmp_path)

    with artifact.csv_path.open() as handle:
        reported = [
            (float(row["Time (h).2"]), float(row["Productivity (g/L/h)"]))
            for row in csv.DictReader(handle)
            if row["Productivity (g/L/h)"]
        ]
    assert reported == [(120.0, 0.025)]
    assert "Productivity (g/L/h)" in assay_metrics(artifact.truth)


def test_ecoli_recombinant_emits_three_phase_layout():
    recipe = RunRecipe(
        name="ecoli_recombinant_phase_smoke",
        seed=91,
        model_key="ecoli_recombinant",
        feed_start_h=8.0,
        induction_h=14.0,
    )
    clean = get_simulator("ecoli_recombinant")(recipe)

    phase_types = [phase.phase_type for phase in clean.phases]
    assert phase_types == ["batch", "feed", "production"]
    feed_phase = clean.phases[1]
    assert feed_phase.start_time_hours == clean.parameters["feed_start_h"]
    assert feed_phase.end_time_hours == clean.parameters["induction_h"]
    assert any(event.event_type == "induction" for event in clean.events)


def test_every_generated_run_has_phases_that_cover_real_time():
    for run in build_campaign("company_history_1k").runs:
        recipe = RunRecipe.model_validate({**RunRecipe().model_dump(), **run.overrides})
        for production_start_h in (recipe.feed_start_h, recipe.induction_h):
            phases = default_phases(
                recipe, production_start_h=production_start_h, feed_start_h=recipe.feed_start_h
            )
            assert phases[0].phase_type == "batch"
            assert phases[-1].phase_type == "production"
            for phase in phases:
                assert phase.end_time_hours > phase.start_time_hours, (
                    f"{run.name} emitted an empty {phase.phase_type} phase"
                )
            for earlier, later in pairwise(phases):
                assert earlier.end_time_hours == later.start_time_hours


def test_committed_preview_phases_cover_real_time():
    for entry in _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl"):
        for phase in entry["phases"]:
            assert phase["end_time_hours"] > phase["start_time_hours"], (
                f"{entry['run_name']} has an empty {phase['phase_type']} phase"
            )


@pytest.mark.parametrize(
    "read_manifest",
    [
        pytest.param(_read_corpus_manifest, id="corpus-loader"),
        pytest.param(_read_manifest, id="visual-qa"),
    ],
)
def test_read_manifest_rejects_invalid_vocabulary(tmp_path, read_manifest):
    base = _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")
    entry = base[0]
    entry["anomaly_profile"] = "low_product"
    bad_manifest = tmp_path / "manifest.jsonl"
    bad_manifest.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValidationError):
        read_manifest(bad_manifest)


@pytest.mark.parametrize("event_type", ["temperature_shift", "production_start"])
def test_read_manifest_accepts_production_transition_types(tmp_path, event_type):
    from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
    from app.db.corpus.manifest import SyntheticRunManifest
    from app.db.corpus.studies import EventWindow

    entry = _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")[0]
    entry["events"][0]["event_type"] = event_type
    entry["expected_run_count"] = 1
    validated = SyntheticRunManifest.model_validate(entry)
    validated.entry_fingerprint = entry_fingerprint(validated)
    validated.corpus_fingerprint = canonical_digest(
        [manifest_fingerprint_payload(validated)], ASCII_COMPACT
    )
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(validated.model_dump_json() + "\n")

    assert _read_corpus_manifest(manifest)[0]["events"][0]["event_type"] == event_type
    assert EventWindow(kind="event", event_type=event_type).event_type == event_type


@pytest.mark.parametrize(
    "mutate",
    [
        lambda entry: entry["phases"][0].__setitem__("phase_type", "bogus"),
        lambda entry: entry["events"][0].__setitem__("event_type", "bogus"),
        lambda entry: entry["phases"][0].__setitem__("unexpected_key", 1),
        lambda entry: entry["events"][0].__setitem__("time_hours", -1.0),
    ],
    ids=["unknown-phase-type", "unknown-event-type", "unexpected-phase-key", "negative-event-time"],
)
def test_read_manifest_rejects_invalid_phase_or_event(tmp_path, mutate):
    base = _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")
    entry = base[0]
    mutate(entry)
    bad_manifest = tmp_path / "manifest.jsonl"
    bad_manifest.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValidationError):
        _read_corpus_manifest(bad_manifest)


@pytest.fixture(scope="session")
def preview_campaign(tmp_path_factory):
    """Generate the preview campaign once per session, shared across xdist workers.

    The worker that wins the marker generates; the others wait for the sentinel it
    writes after the generator returns, because the manifest exists, empty, before its
    rows are written.
    """
    shared = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        shared = shared.parent
    out_dir = shared / "preview_campaign"
    done = shared / "preview_campaign.done"
    campaign = build_campaign("company_history_preview")
    try:
        os.mkdir(out_dir)
    except FileExistsError:
        deadline = time.monotonic() + 600
        while not done.exists():
            if time.monotonic() > deadline:
                raise TimeoutError(f"no preview campaign appeared in {out_dir}") from None
            time.sleep(0.5)
    else:
        simulate_campaign(campaign, RunRecipe(), out_dir)
        done.touch()
    artifacts = [
        Artifact(
            csv_path=out_dir / entry["csv_path"],
            truth_path=out_dir / entry["truth_path"],
            truth=json.loads((out_dir / entry["truth_path"]).read_text()),
            manifest=SyntheticRunManifest.model_validate(entry),
        )
        for entry in _read_corpus_manifest(out_dir / "manifest.jsonl")
    ]
    return campaign, out_dir, artifacts


def test_company_history_preview_manifest_covers_all_model_keys(preview_campaign):
    _campaign, tmp_path, artifacts = preview_campaign

    assert len(artifacts) == 12
    manifest_rows = [
        json.loads(line) for line in (tmp_path / "manifest.jsonl").read_text().splitlines() if line
    ]
    model_keys = {row["model_key"] for row in manifest_rows}
    assert model_keys == {
        "ecoli_recombinant",
        "cho_fed_batch",
        "pichia_methanol",
        "yeast_ethanol",
        "bacillus_secreted",
        "penicillium_penicillin",
    }
    assert {
        (
            row["manifest_schema_version"],
            row["campaign"],
            row["generator_revision"],
        )
        for row in manifest_rows
    } == {(2, "company_history_preview", "v4-mechanistic-10")}
    assert all((tmp_path / row["csv_path"]).exists() for row in manifest_rows)
    assert all((tmp_path / row["truth_path"]).exists() for row in manifest_rows)
    assert all(row["expected_measurement_count"] > 0 for row in manifest_rows)
    assert sum(row["expected_measurement_count"] for row in manifest_rows) == 94497


def _verified_preview_manifest(directory):
    rows = [json.loads(line) for line in (directory / "manifest.jsonl").read_text().splitlines()]
    manifests = [SyntheticRunManifest.model_validate(row) for row in rows]
    for manifest in manifests:
        for path, expected_hash in (
            (manifest.csv_path, manifest.csv_sha256),
            (manifest.truth_path, manifest.truth_sha256),
        ):
            assert hashlib.sha256((directory / path).read_bytes()).hexdigest() == expected_hash
        assert entry_fingerprint(manifest) == manifest.entry_fingerprint
    fingerprint = canonical_digest(
        [
            manifest_fingerprint_payload(manifest)
            for manifest in sorted(manifests, key=lambda item: item.corpus_run_key)
        ],
        ASCII_COMPACT,
    )
    assert all(manifest.corpus_fingerprint == fingerprint for manifest in manifests)
    return rows


def _assert_preview_matches_committed(generated_dir):
    committed = sorted(p for p in PREVIEW_DIR.iterdir() if p.is_file())
    assert committed, "no committed preview fixtures found"
    assert {p.name for p in generated_dir.iterdir() if p.is_file()} == {p.name for p in committed}

    committed_rows = _verified_preview_manifest(PREVIEW_DIR)
    generated_rows = _verified_preview_manifest(generated_dir)
    # These digests depend on the two portable diagnostics; verify identities before comparing.
    for rows in (committed_rows, generated_rows):
        for row in rows:
            for key in ("truth_sha256", "entry_fingerprint", "corpus_fingerprint"):
                del row[key]
    assert json.dumps(generated_rows, sort_keys=True) == json.dumps(committed_rows, sort_keys=True)

    for path in committed:
        regenerated = generated_dir / path.name
        if path.name == "manifest.jsonl":
            continue
        if path.name.endswith(".truth.json"):
            expected = json.loads(path.read_text())
            actual = json.loads(regenerated.read_text())
            # Linux and macOS reductions differ by up to 13 ULPs in these balance diagnostics.
            for key in ("evaporated_volume_l", "maximum_working_volume_l"):
                reference = expected["balance"][key]
                value = actual["balance"][key]
                assert type(value) is type(reference)
                assert math.isfinite(reference) and math.isfinite(value)
                assert (
                    math.nextafter(reference, -math.inf, steps=16)
                    <= value
                    <= math.nextafter(reference, math.inf, steps=16)
                ), f"{path.name}: balance.{key} exceeds 16 ULPs"
                actual["balance"][key] = reference
            assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), (
                f"{path.name} drifted outside the portable balance diagnostics"
            )
        else:
            assert regenerated.read_bytes() == path.read_bytes(), (
                f"{path.name} drifted from committed fixture"
            )


def test_committed_preview_fixtures_match_fresh_generator_output(preview_campaign):
    _, out_dir, _ = preview_campaign
    _assert_preview_matches_committed(out_dir)


def test_company_history_1k_factory_declares_company_scale_corpus():
    campaign = build_campaign("company_history_1k")

    assert len(campaign.runs) == 1000
    assert len({run.seed for run in campaign.runs}) == 1000
    assert len({run.name for run in campaign.runs}) == 1000
    assert [run.corpus_run_key for run in campaign.runs[:12]] == [
        run.corpus_run_key for run in build_campaign("company_history_preview").runs
    ]
    assert {run.overrides["site"] for run in campaign.runs} == {
        "Redwood City PD",
        "Durham GMP",
        "Basel Pilot",
        "Singapore MSAT",
        "Cork Supply",
    }
    assert {run.overrides["scale_l"] for run in campaign.runs} == {2.0, 15.0, 250.0, 2000.0}


def test_generated_campaigns_keep_induction_at_or_after_feed_start():
    """Jitter must never invert feed-start/induction order (#549)."""
    bases = {program["program"]: program for program in PROGRAMS}
    assert any(program["induction_h"] == program["feed_start_h"] for program in PROGRAMS), (
        "no tied program left to exercise the clamp"
    )

    for name in generated_campaign_names():
        runs = build_campaign(name).runs
        assert runs
        for run in runs:
            overrides = run.overrides
            base = bases.get(overrides.get("program"))
            if base is None:
                # The alpha QA fixtures keep their TOML recipes and no program.
                continue
            assert overrides["operation_mode"] == "fed_batch"
            if base["induction_h"] >= base["feed_start_h"]:
                assert overrides["induction_h"] >= overrides["feed_start_h"], run.name


def test_generated_manifest_has_canonical_identity_and_artifact_hashes(preview_campaign):
    campaign, _tmp_path, artifacts = preview_campaign

    fingerprints = {artifact.manifest.corpus_fingerprint for artifact in artifacts}
    assert len(fingerprints) == 1
    assert len(next(iter(fingerprints))) == 64
    assert [artifact.manifest.corpus_run_key for artifact in artifacts] == [
        run.corpus_run_key for run in campaign.runs
    ]
    for artifact in artifacts:
        manifest = artifact.manifest
        assert manifest.expected_run_count == 12
        assert manifest.csv_sha256 == hashlib.sha256(artifact.csv_path.read_bytes()).hexdigest()
        assert manifest.truth_sha256 == hashlib.sha256(artifact.truth_path.read_bytes()).hexdigest()
        assert len(manifest.entry_fingerprint) == 64


def test_company_history_preview_csvs_parse_with_assay_metrics():
    base = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"
    manifest = [
        json.loads(line)
        for line in (base / "manifest.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert manifest
    for entry in manifest:
        truth = json.loads((base / entry["truth_path"]).read_text())
        assert assay_metrics(truth), entry["csv_path"]
        parsed = CSVProcessor(db=None, require_db=False).parse_to_raw(str(base / entry["csv_path"]))
        assert parsed["success"], entry["csv_path"]


def test_sensor_noise_clamps_only_non_negative_metrics():
    rows = [
        {"Time (h)": round(i * 0.1, 3), "Glucose (g/L)": 0.0001, "Redox (mV)": 0.0001}
        for i in range(80)
    ]
    clamped = sample_metric(rows, "Glucose (g/L)", 0.1, seed=3, noise_fraction=5.0)
    unclamped = sample_metric(rows, "Redox (mV)", 0.1, seed=3, noise_fraction=5.0)

    assert clamped and all(point.value >= 0.0 for point in clamped)
    assert any(point.value < 0.0 for point in unclamped)


def test_sensor_noise_preserves_cumulative_delivered_metrics():
    rows = [{"Time (h)": round(i * 0.1, 3), "Feed Delivered (kg)": i * 0.001} for i in range(80)]

    sampled = sample_metric(rows, "Feed Delivered (kg)", 0.1, seed=9, noise_fraction=5.0)
    values = [point.value for point in sampled]

    assert all(current >= previous for previous, current in pairwise(values))


def test_get_simulator_rejects_unknown_model_key():
    with pytest.raises(ValueError, match="Unknown synthetic model"):
        get_simulator("does_not_exist")


def test_company_history_anomaly_mix_and_pathologies():
    campaign = build_campaign("company_history_1k")

    profiles = [run.overrides["anomaly_profile"] for run in campaign.runs]
    assert profiles.count("normal") == 650
    assert profiles.count("process_development") == 200
    assert profiles.count("underperforming") == 100
    assert profiles.count("pathology") == 50

    pathology_runs = [r for r in campaign.runs if r.overrides["anomaly_profile"] == "pathology"]
    assert all(run.pathologies for run in pathology_runs)
    kinds = {spec.kind for run in pathology_runs for spec in run.pathologies}
    assert kinds == {"spike", "flatline", "range_excursion", "dropout"}


def test_pathology_round_trips_to_expected_flag(tmp_path):
    artifact = simulate_recipe(
        RunRecipe(
            name="pathology_smoke",
            seed=5,
            model_key="ecoli_recombinant",
            anomaly_profile="pathology",
            pathologies=[
                PathologySpec(
                    kind="spike",
                    metric="DO (%)",
                    start_h=12.0,
                    magnitude=30.0,
                    expected_rule="spike",
                ),
            ],
        ),
        tmp_path,
    )

    flags = artifact.truth["expected_validation_flags"]
    assert any(flag["rule"] == "spike" and flag["metric"] == "DO (%)" for flag in flags)


def test_company_history_preview_passes_visual_qa(preview_campaign):
    _campaign, tmp_path, _artifacts = preview_campaign

    manifest = _read_manifest(tmp_path / "manifest.jsonl")
    corpus = _load_corpus(tmp_path, manifest)
    report = _qa_report(manifest, corpus)

    assert report["run_count"] == 12
    assert report["failed_checks"] == []
    assert report["warnings"] == []


def test_parse_csv_raises_on_non_numeric_cell(tmp_path):
    csv_path = tmp_path / "run.csv"
    csv_path.write_text("Time (h),Glucose (g/L)\n0.0,1.5\n1.0,not_a_number\n")

    with pytest.raises(ValueError, match="non-numeric value for metric 'Glucose"):
        _parse_csv(csv_path)


def test_parse_csv_skips_empty_cells_without_raising(tmp_path):
    csv_path = tmp_path / "run.csv"
    csv_path.write_text("Time (h),Glucose (g/L)\n0.0,1.5\n1.0,\n2.0,2.5\n")

    series = _parse_csv(csv_path)

    assert series["Glucose (g/L)"] == [(0.0, 1.5), (2.0, 2.5)]


@pytest.mark.integration
def test_load_corpus_round_trips_preview_run_into_db(requires_postgres):
    entry = _read_corpus_manifest(PREVIEW_DIR / "manifest.jsonl")[0]
    csv_path = PREVIEW_DIR / entry["csv_path"]
    expected_checksum = hashlib.sha256(csv_path.read_bytes()).hexdigest()

    engine = create_engine(os.environ["DATABASE_URL"])
    session_factory = sessionmaker(bind=engine)
    db = session_factory()
    try:
        seed_metrics(db)
        workspace = Workspace(
            id=DEVELOPMENT_SANDBOX_ID,
            slug="corpus-round-trip",
            name="Corpus Round Trip",
            status="active",
        )
        db.add(workspace)
        db.flush()

        db.commit()

        first_load = load_corpus(
            db,
            PREVIEW_DIR / "manifest.jsonl",
            workspace=workspace,
            actor="test-corpus-loader",
            limit=1,
        )
        assert first_load.created == 1

        run = db.query(Run).filter(Run.name == entry["run_name"]).one()
        assert run.workspace_id == workspace.id
        for field in (
            "manifest_schema_version",
            "corpus_name",
            "corpus_run_key",
            "corpus_fingerprint",
            "entry_fingerprint",
            "csv_sha256",
            "truth_sha256",
            "campaign",
            "generator_revision",
            "program",
            "site",
            "scale_l",
            "product",
            "model_key",
            "operation_mode",
            "anomaly_profile",
            "seed",
            "tags",
        ):
            assert run.run_metadata[field] == entry[field]
        assert (run.organism_code, run.strain) == CORPUS_ORGANISMS[entry["organism"]]
        assert "organism" not in run.run_metadata

        source = (
            db.query(DataSource)
            .filter(DataSource.run_id == run.id, DataSource.source_kind == "timeseries")
            .one()
        )
        assert source.workspace_id == workspace.id
        assert source.checksum == expected_checksum
        assert source.source_name == entry["run_name"]
        uploaded = db.get(UploadedFile, source.uploaded_file_id)
        assert uploaded is not None
        retained_csv = resolve_upload_path(uploaded.file_path)
        assert retained_csv.is_file()
        assert retained_csv.read_bytes() == csv_path.read_bytes()

        phases = db.query(ProcessPhase).filter(ProcessPhase.run_id == run.id).all()
        events = db.query(RunEvent).filter(RunEvent.run_id == run.id).all()
        assert len(phases) == len(entry["phases"])
        assert len(events) == len(entry["events"])
        assert {p.phase_type for p in phases} == {"batch", "feed", "production"}
        assert {e.event_type for e in events} == {
            "inoculation",
            "feed_start",
            "induction",
            "harvest",
        }

        sample_count = db.query(Sample).filter(Sample.run_id == run.id).count()
        assay_count = db.query(AssayResult).filter(AssayResult.run_id == run.id).count()
        assert sample_count >= 1
        assert assay_count >= 1
        resolved_codes = {
            code
            for (code,) in (
                db.query(MeasurementType.code)
                .join(AssayResult, AssayResult.measurement_type_id == MeasurementType.id)
                .filter(AssayResult.run_id == run.id)
                .distinct()
                .all()
            )
        }
        assert resolved_codes == {
            "acetate_conc",
            "dry_cell_weight",
            "glucose",
            "product_concentration",
        }

        second_load = load_corpus(
            db,
            PREVIEW_DIR / "manifest.jsonl",
            workspace=workspace,
            actor="test-corpus-loader",
            limit=1,
        )
        assert second_load.skipped == 1
        assert db.query(Run).filter(Run.name == entry["run_name"]).count() == 1
        assert db.query(DataSource).filter(DataSource.run_id == run.id).count() == 2
        assert db.query(Sample).filter(Sample.run_id == run.id).count() == sample_count
        assert db.query(AssayResult).filter(AssayResult.run_id == run.id).count() == assay_count
        ledger = db.query(CorpusLoad).one()
        assert ledger.created_count == 1
        assert ledger.status == "limited"
    finally:
        db.rollback()
        db.close()


@pytest.mark.integration
def test_glucose_and_product_resolve_to_single_canonical_metric(requires_postgres):
    """The resolver strips a trailing (unit), so two active metrics can tie on a term."""
    engine = create_engine(os.environ["DATABASE_URL"])
    session_factory = sessionmaker(bind=engine)
    db = session_factory()
    try:
        seed_metrics(db)

        resolver = MetricResolver(db)
        expected = {
            "Glucose (g/L)": "glucose",
            "Product Concentration (g/L)": "product_concentration",
        }
        for column, code in expected.items():
            result = resolver.resolve(column)
            assert result.metric is not None, f"{column!r} resolved ambiguously"
            assert result.metric.code == code
            assert result.confidence == 100.0
            assert len(result.candidates) == 1
    finally:
        db.rollback()
        db.close()


def test_resolved_temperature_shift_drives_cho_events_and_preserves_plan():
    recipe = RunRecipe(
        name="cho_delayed",
        seed=42,
        dt_h=0.25,
        model_key="cho_fed_batch",
        duration_h=312,
        feed_start_h=48,
        induction_h=72,
        anomaly_profile="process_development",
    )
    clean = get_simulator("cho_fed_batch")(recipe)
    event = next(event for event in clean.events if event.event_type == "temperature_shift")
    assert event.time_hours == 168
    assert "Temperature shift" in event.description
    assert clean.phases[-1].start_time_hours == event.time_hours
    assert clean.planned_conditions["temperature_shift_h"] == 144
    assert clean.recorded_conditions["temperature_shift_h"] == 168
    assert clean.phases[0].end_time_hours == clean.parameters["feed_start_h"]


@pytest.mark.parametrize(
    "model_key,expected_type",
    [
        ("ecoli_recombinant", "induction"),
        ("pichia_methanol", "induction"),
        ("bacillus_secreted", "production_start"),
        ("penicillium_penicillin", "production_start"),
        ("yeast_ethanol", None),
    ],
)
def test_family_production_events_describe_actual_transitions(model_key, expected_type):
    recipe = next(program for program in PROGRAMS if program["model_key"] == model_key)
    clean = get_simulator(model_key)(RunRecipe.model_validate(recipe))
    transitions = [
        event
        for event in clean.events
        if event.event_type not in {"inoculation", "feed_start", "harvest"}
    ]
    assert [event.event_type for event in transitions] == (
        [expected_type] if expected_type is not None else []
    )
    if transitions:
        assert transitions[0].time_hours == clean.recorded_conditions["production_start_h"]
        assert clean.phases[-1].start_time_hours == transitions[0].time_hours


@pytest.mark.parametrize(
    "production_start_h,expected_start", [(None, 15.0), (10.0, 10.0), (8.0, 8.0)]
)
def test_phase_fallback_applies_only_without_a_production_anchor(
    production_start_h, expected_start
):
    recipe = RunRecipe(duration_h=100, feed_start_h=10)
    phases = default_phases(recipe, production_start_h=production_start_h, feed_start_h=10)
    assert phases[-1].start_time_hours == expected_start
    assert ("feed" in [phase.phase_type for phase in phases]) == (production_start_h is None)
